"""Filesystem boundary enforcement.

All repository reads go through ``RepoRoot``: explicit root only, canonical containment
checks, no symlink or junction following, regular files only, byte caps, credential
stores and ``.env`` files skipped, open with O_NOFOLLOW where available and an fstat
check against the lstat result.
"""

from __future__ import annotations

import os
import stat

from .util import BoundaryError, UsageError, any_glob, to_posix

# Directories never descended into (tool caches, VCS metadata, package installs).
HARD_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "jspm_packages", "__pycache__",
    ".venv", "venv", ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".next",
    ".nuxt", ".svelte-kit", ".turbo", ".parcel-cache", ".cache", ".gradle", ".idea", ".eggs",
    ".terraform", ".yarn", ".pnpm-store",
}
# Vendored code and build output: excluded with a coverage note.
VENDOR_DIRS = {"vendor", "third_party", "third-party", "thirdparty", "vendored"}
BUILD_DIRS = {"dist", "build", "out", "coverage", ".output", "site-packages", "egg-info"}
# Credential stores: never read.
SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".gpg", ".azure", ".kube", ".docker", ".password-store", ".config"}
SENSITIVE_FILES = {
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".htpasswd", ".pgpass",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials", "credentials.json",
}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".kdbx", ".ppk")
ENV_ALLOWED = {".env.example", ".env.sample", ".env.template", ".env.dist", "example.env", "sample.env"}

_REPARSE_LINK_TAGS = {0xA000000C, 0xA0000003}  # symlink, mount point (junction)


def is_link_stat(st) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    tag = getattr(st, "st_reparse_tag", 0)
    return bool(tag) and tag in _REPARSE_LINK_TAGS


def sensitive_reason(rel: str):
    """Return a reason string if the repo-relative path must never be read."""
    parts = rel.split("/")
    for part in parts[:-1]:
        if part in SENSITIVE_DIRS:
            return "credential_store"
    name = parts[-1]
    lower = name.lower()
    if lower in SENSITIVE_FILES:
        return "credential_file"
    if lower.endswith(SENSITIVE_SUFFIXES):
        return "key_material"
    if lower == ".env" or (lower.startswith(".env.") and lower not in ENV_ALLOWED):
        return "env_file"
    if lower.endswith(".env") and lower not in ENV_ALLOWED and lower != ".env":
        return "env_file"
    return None


def dir_exclusion(name: str):
    if name in HARD_SKIP_DIRS:
        return "tooling"
    if name in SENSITIVE_DIRS:
        return "credential_store"
    if name in VENDOR_DIRS:
        return "vendored"
    if name in BUILD_DIRS or name.endswith(".egg-info"):
        return "build_output"
    return None


def path_exclusion(rel: str):
    """Exclusion reason for a repo-relative file path based on its directory components."""
    for part in rel.split("/")[:-1]:
        reason = dir_exclusion(part)
        if reason:
            return reason
    return None


def _is_broad(real: str) -> bool:
    real_norm = os.path.normcase(real)
    if os.path.dirname(real) == real:
        return True
    home = os.path.expanduser("~")
    try:
        home_real = os.path.normcase(os.path.realpath(home))
    except OSError:
        home_real = None
    if home_real and (real_norm == home_real or real_norm == os.path.normcase(os.path.dirname(home_real))):
        return True
    return False


def validate_rel_path(path: str) -> str:
    """Validate a repo-relative path taken from untrusted input (diffs, CLI). Returns posix form."""
    if not path or "\x00" in path:
        raise BoundaryError("empty or NUL-containing path")
    p = to_posix(path)
    if p.startswith("/") or (len(p) > 1 and p[1] == ":") or p.startswith("//"):
        raise BoundaryError("absolute path not allowed: %s" % path[:120])
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise BoundaryError("path traversal not allowed: %s" % path[:120])
    if not parts:
        raise BoundaryError("empty path")
    return "/".join(parts)


class RepoRoot:
    def __init__(self, path: str, allow_broad_root: bool = False):
        if not path:
            raise UsageError("--repo is required")
        real = os.path.realpath(os.path.abspath(path))
        if not os.path.isdir(real):
            raise UsageError("repository path is not a directory: %s" % path)
        if _is_broad(real) and not allow_broad_root:
            raise BoundaryError(
                "refusing to analyse a home directory or filesystem root (%s); pass a project "
                "directory or --allow-broad-root" % os.path.basename(real))
        self.real = real
        self._norm = os.path.normcase(real)
        self.name = os.path.basename(real) or real

    def contains(self, abs_path: str) -> bool:
        cand = os.path.normcase(os.path.realpath(abs_path))
        return cand == self._norm or cand.startswith(self._norm.rstrip("\\/") + os.sep)

    def abs(self, rel: str) -> str:
        return os.path.join(self.real, *rel.split("/"))

    def to_rel(self, abs_path: str) -> str:
        rel = os.path.relpath(os.path.realpath(abs_path), self.real)
        return to_posix(rel)

    def user_path(self, path: str) -> str:
        """Map a user-supplied path (absolute inside the root, or relative) to a repo-relative path."""
        p = path.strip()
        if os.path.isabs(p):
            real = os.path.realpath(p)
            if not self.contains(real):
                raise BoundaryError("path is outside the repository: %s" % path)
            rel = self.to_rel(real)
            return validate_rel_path(rel)
        rel = validate_rel_path(p)
        abs_p = self.abs(rel)
        if os.path.lexists(abs_p) and not self.contains(abs_p):
            raise BoundaryError("path resolves outside the repository through a link: %s" % path)
        return rel

    def lstat(self, rel: str):
        try:
            return os.lstat(self.abs(rel))
        except OSError:
            return None

    def safe_read(self, rel: str, max_bytes: int):
        """Read a regular file inside the root. Returns (bytes|None, reason|None)."""
        reason = sensitive_reason(rel)
        if reason:
            return None, reason
        abs_p = self.abs(rel)
        try:
            st = os.lstat(abs_p)
        except OSError:
            return None, "missing"
        if is_link_stat(st):
            return None, "symlink"
        if not stat.S_ISREG(st.st_mode):
            return None, "not_regular_file"
        parent = os.path.dirname(abs_p)
        if not self.contains(parent):
            return None, "outside_root"
        if st.st_size > max_bytes:
            return None, "too_large"
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NOCTTY", 0)
        try:
            fd = os.open(abs_p, flags)
        except OSError:
            return None, "unreadable"
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode):
                return None, "not_regular_file"
            if st.st_ino and fst.st_ino and st.st_ino != fst.st_ino:
                return None, "changed_during_read"
            chunks = []
            remaining = max_bytes + 1
            while remaining > 0:
                chunk = os.read(fd, min(remaining, 1 << 20))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
        except OSError:
            return None, "unreadable"
        finally:
            os.close(fd)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            return None, "too_large"
        return data, None

    def walk(self, excludes=(), skip_abs=()):
        """Yield (rel, size, exclusion_reason) for files below the root, without following links.

        Returns a generator; directories excluded by policy are reported once with a
        trailing slash in ``rel`` and size -1.
        """
        skip_norm = {os.path.normcase(os.path.realpath(p)) for p in skip_abs if p}
        stack = [""]
        while stack:
            rel_dir = stack.pop()
            abs_dir = self.abs(rel_dir) if rel_dir else self.real
            try:
                with os.scandir(abs_dir) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                yield (rel_dir + "/" if rel_dir else "./", -1, "unreadable_directory")
                continue
            subdirs = []
            for entry in entries:
                rel = entry.name if not rel_dir else rel_dir + "/" + entry.name
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if is_link_stat(st) or entry.is_symlink():
                    yield (rel, 0, "symlink")
                    continue
                if stat.S_ISDIR(st.st_mode):
                    if os.path.normcase(entry.path) in skip_norm:
                        continue
                    reason = dir_exclusion(entry.name)
                    if reason is None and excludes and any_glob(rel, excludes):
                        reason = "user_excluded"
                    if reason:
                        if reason != "tooling":
                            yield (rel + "/", -1, reason)
                        continue
                    subdirs.append(rel)
                elif stat.S_ISREG(st.st_mode):
                    reason = sensitive_reason(rel)
                    if reason is None and excludes and any_glob(rel, excludes):
                        reason = "user_excluded"
                    yield (rel, st.st_size, reason)
                else:
                    yield (rel, 0, "special_file")
            stack.extend(reversed(subdirs))
