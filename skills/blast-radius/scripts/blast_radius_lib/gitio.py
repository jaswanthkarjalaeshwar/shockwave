"""Hardened, read-only git access.

Every invocation uses ``git --no-pager`` with configuration overrides that disable
fsmonitor, hooks, external diff, pagers, signature display and all network protocols,
and a minimal environment. ``--no-ext-diff --no-textconv`` are passed to diff commands.
A preflight reads ``git config --list --show-origin --show-scope`` (reading config runs
nothing) and records repository-controlled dangerous keys as security events. No git
command used by BlastRadius reads working-tree content (see wtdiff.py), so filter drivers
never run; ``core.worktree`` and git-directory redirects are blocked.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile

from . import subproc
from .util import BoundaryError, to_posix

_REV_RE = re.compile(r"^[A-Za-z0-9._/@^~{}:+\-]{1,200}$")

_DANGEROUS_EXACT = {
    "core.fsmonitor": "runs a program on status/diff index refresh",
    "core.pager": "runs a pager program",
    "core.editor": "runs an editor program",
    "core.sshcommand": "runs an ssh program",
    "core.askpass": "runs a credential prompt program",
    "core.gitproxy": "runs a proxy program",
    "core.hookspath": "redirects hooks",
    "core.worktree": "redirects the working tree outside the repository",
    "core.attributesfile": "adds attribute rules (may activate filter drivers)",
    "credential.helper": "runs a credential helper",
    "include.path": "includes another config file",
    "gpg.program": "runs a signature program",
    "gpg.ssh.program": "runs a signature program",
    "gpg.x509.program": "runs a signature program",
    "sequence.editor": "runs an editor program",
    "uploadpack.packobjectshook": "runs a program on upload-pack",
    "core.alternaterefscommand": "runs a program for alternate refs",
    "diff.external": "runs an external diff program",
}
_DANGEROUS_PATTERNS = [
    (re.compile(r"^filter\..+\.(clean|smudge|process)$"), "filter driver runs a program on worktree content"),
    (re.compile(r"^diff\..+\.(textconv|command)$"), "diff driver runs a program"),
    (re.compile(r"^includeif\..+\.path$"), "conditionally includes another config file"),
    (re.compile(r"^pager\..+$"), "runs a pager program"),
]


class GitError(Exception):
    pass


def blob_id(data: bytes, hex_len: int) -> str:
    """git's object id for a blob with this content (SHA-1 or SHA-256 repositories)."""
    header = b"blob %d\x00" % len(data)
    digest = hashlib.sha256 if hex_len == 64 else hashlib.sha1
    return digest(header + data).hexdigest()


def git_available() -> bool:
    return shutil.which("git") is not None


def _git_env():
    keep = ("PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR",
            "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "PROGRAMDATA",
            "XDG_CONFIG_HOME")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_PAGER": "cat",
        "PAGER": "cat",
        "LC_ALL": "C",
        "LANG": "C",
        "GCM_INTERACTIVE": "never",
    })
    return env


def validate_rev(rev: str) -> str:
    if not rev or rev.startswith("-") or not _REV_RE.match(rev):
        raise BoundaryError("invalid revision argument: %r" % rev[:80])
    return rev


class Git:
    def __init__(self, root, timeout: float = 120.0, max_output: int = 256 << 20):
        self.root = root
        self.timeout = timeout
        self.max_output = max_output
        self.exe = shutil.which("git")
        self._hooks = None
        self.top = None          # absolute toplevel
        self.prefix = ""         # root relative to toplevel ("" or "sub/dir/")
        self.events = []         # security events (dicts without ids)
        self.notes = []
        self.redirect_blocked = None  # reason string when the git directory is redirected outside the repository
        self.filter_names = []       # repository-scope filter drivers (reported, never run)
        self.blocked = None       # reason string when all git operations are refused
        self.shallow = False
        self.head = None
        self.commands_run = 0

    # ------------------------------------------------------------------ plumbing
    def _hooks_dir(self):
        if self._hooks is None:
            self._hooks = tempfile.mkdtemp(prefix="br-nohooks-")
        return self._hooks

    def close(self):
        if self._hooks and os.path.isdir(self._hooks):
            shutil.rmtree(self._hooks, ignore_errors=True)
        self._hooks = None

    def base_argv(self):
        hooks = to_posix(self._hooks_dir())
        cfg = [
            "core.fsmonitor=false", "core.hooksPath=" + hooks, "core.untrackedCache=false", "diff.external=",
            "protocol.allow=never", "core.pager=cat", "log.showSignature=false", "color.ui=never",
            "diff.mnemonicPrefix=false", "diff.noprefix=false", "diff.relative=false", "core.quotePath=true",
            "credential.helper=", "gc.auto=0", "maintenance.auto=false", "submodule.recurse=false",
        ]
        argv = [self.exe, "--no-pager"]
        for item in cfg:
            argv += ["-c", item]
        return argv

    def run(self, args, cwd=None, input_bytes=None, ok_codes=(0,), max_output=None):
        if not self.exe:
            raise GitError("git executable not found")
        argv = self.base_argv() + list(args)
        self.commands_run += 1
        res = subproc.run(argv, cwd=cwd or self.top or self.root.real, env=_git_env(), timeout=self.timeout,
                          max_stdout=max_output or self.max_output, input_bytes=input_bytes)
        if res.timed_out:
            raise GitError("git %s timed out" % args[0])
        if res.truncated:
            raise GitError("git %s output exceeded the byte cap" % args[0])
        if res.returncode not in ok_codes:
            msg = res.stderr.decode("utf-8", "replace").strip().splitlines()
            raise GitError("git %s failed: %s" % (args[0], (msg[-1] if msg else "exit %s" % res.returncode)[:300]))
        return res

    # ------------------------------------------------------------------ preflight
    def preflight(self):
        """Locate the repository and inspect its configuration. Never raises for policy issues."""
        try:
            res = self.run(["rev-parse", "--is-inside-work-tree", "--show-toplevel", "--absolute-git-dir",
                            "--is-shallow-repository"], cwd=self.root.real)
        except GitError as exc:
            self.blocked = "not a usable git work tree (%s)" % exc
            return False
        lines = res.stdout.decode("utf-8", "replace").splitlines()
        if len(lines) < 4 or lines[0].strip() != "true":
            self.blocked = "not inside a git work tree"
            return False
        top = os.path.realpath(lines[1].strip())
        git_dir = os.path.realpath(lines[2].strip())
        self.shallow = lines[3].strip() == "true"
        top_n = os.path.normcase(top)
        root_n = os.path.normcase(self.root.real)
        if top_n == root_n:
            self.prefix = ""
        elif root_n.startswith(top_n.rstrip("\\/") + os.sep):
            self.prefix = to_posix(os.path.relpath(self.root.real, top)) + "/"
            self.notes.append("the analysed directory is a subdirectory of the git work tree; changes outside it are ignored")
        else:
            self.blocked = "git reports a work tree outside the analysed directory (core.worktree or a .git redirect)"
            self.events.append({"kind": "git_worktree_redirect", "action": "blocked",
                                "detail": "git work tree is not the analysed directory or its ancestor"})
            return False
        self.top = top
        git_n = os.path.normcase(git_dir)
        if not (git_n.startswith(top_n.rstrip("\\/") + os.sep)):
            parts = to_posix(git_dir).split("/")
            if "worktrees" not in parts and "modules" not in parts:
                self.events.append({"kind": "git_dir_redirect", "action": "blocked",
                                    "detail": "the git directory lies outside the work tree and is not a linked worktree "
                                              "or submodule; git selectors refused unless --trust-repo-config"})
                self.redirect_blocked = "the git directory is redirected outside the repository"
        self._inspect_config(git_dir)
        try:
            head = self.run(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], ok_codes=(0, 1))
            sha = head.stdout.decode("ascii", "replace").strip()
            self.head = sha or None
        except GitError:
            self.head = None
        return True

    def _inspect_config(self, git_dir):
        entries = []
        try:
            res = self.run(["config", "--list", "--show-origin", "--show-scope", "-z"])
            fields = res.stdout.split(b"\x00")
            i = 0
            while i + 2 < len(fields):
                scope = fields[i].decode("utf-8", "replace")
                origin = fields[i + 1].decode("utf-8", "replace")
                kv = fields[i + 2].decode("utf-8", "replace")
                key, _, value = kv.partition("\n")
                entries.append((scope, origin, key, value))
                i += 3
        except GitError:
            try:
                res = self.run(["config", "--list", "--show-origin", "-z"])
                fields = res.stdout.split(b"\x00")
                for i in range(0, len(fields) - 1, 2):
                    origin = fields[i].decode("utf-8", "replace")
                    key, _, value = fields[i + 1].decode("utf-8", "replace").partition("\n")
                    scope = "local" if ".git/config" in origin.replace("\\", "/") else "global"
                    entries.append((scope, origin, key, value))
            except GitError as exc:
                self.notes.append("could not read git configuration: %s" % exc)
                return
        filters = set()
        for scope, _origin, key, _value in entries:
            low = key.lower()
            reason = _DANGEROUS_EXACT.get(low)
            if reason is None:
                for pattern, why in _DANGEROUS_PATTERNS:
                    if pattern.match(low):
                        reason = why
                        break
            if reason is None or scope not in ("local", "worktree"):
                continue
            if low.startswith("filter."):
                filters.add(key[len("filter."):key.rfind(".")])
                continue
            action = "neutralized"
            detail = "repository-scope config key %s (%s); overridden on every git call or never invoked" % (key, reason)
            if low == "core.worktree":
                action = "blocked"
                self.blocked = "repository config sets core.worktree"
                detail = "repository-scope config key %s redirects the work tree; git selectors refused" % key
            elif low == "core.attributesfile":
                action = "flagged"
                detail = ("repository-scope config key %s adds attribute rules; BlastRadius never runs filter drivers, "
                          "so attributes cannot trigger execution" % key)
            self.events.append({"kind": "dangerous_git_config", "action": action, "detail": detail})
        for name in sorted(filters):
            self.filter_names.append(name)
            self.events.append({"kind": "dangerous_git_config", "action": "flagged",
                                "detail": "repository-scope filter driver '%s' is configured. BlastRadius never runs filter "
                                          "drivers: working-tree changes are computed in Python from raw index or HEAD "
                                          "blobs and files read directly, and no git command reads working-tree "
                                          "content" % name})

    # ------------------------------------------------------------------ queries
    def to_root_rel(self, top_rel: str):
        if not self.prefix:
            return top_rel
        if top_rel.startswith(self.prefix):
            return top_rel[len(self.prefix):]
        return None

    def to_top_rel(self, root_rel: str) -> str:
        return self.prefix + root_rel

    def resolve_commit(self, rev: str):
        validate_rev(rev)
        res = self.run(["rev-parse", "--verify", "--quiet", "--end-of-options", rev + "^{commit}"], ok_codes=(0, 1))
        sha = res.stdout.decode("ascii", "replace").strip()
        return sha if re.fullmatch(r"[0-9a-f]{40,64}", sha or "") else None

    def merge_base(self, a: str, b: str):
        res = self.run(["merge-base", "--end-of-options", a, b], ok_codes=(0, 1))
        sha = res.stdout.decode("ascii", "replace").strip()
        return sha or None

    def diff(self, mode: str, base=None, head=None) -> bytes:
        flags = ["--no-ext-diff", "--no-textconv", "--no-color", "-U0", "-M", "-C", "--full-index",
                 "--src-prefix=a/", "--dst-prefix=b/", "--ignore-submodules=all", "--ignore-cr-at-eol"]
        if mode == "staged":
            args = ["diff", "--cached"] + flags
        elif mode == "unstaged":
            args = ["diff"] + flags
        elif mode == "worktree":
            args = ["diff"] + flags + ["--end-of-options", base or "HEAD"]
        elif mode == "revs":
            args = ["diff"] + flags + ["--end-of-options", base, head]
        else:
            raise ValueError(mode)
        args.append("--")
        if self.prefix:
            args.append(self.prefix.rstrip("/"))
        return self.run(args).stdout

    def untracked(self):
        args = ["ls-files", "-z", "--others", "--exclude-standard", "--"]
        if self.prefix:
            args.append(self.prefix.rstrip("/"))
        res = self.run(args)
        out = []
        for raw in res.stdout.split(b"\x00"):
            if raw:
                rel = self.to_root_rel(raw.decode("utf-8", "surrogateescape"))
                if rel:
                    out.append(rel)
        return sorted(out)

    def listed_files(self):
        """Tracked plus untracked-not-ignored files (paths relative to the analysed root)."""
        args = ["ls-files", "-z", "--cached", "--others", "--exclude-standard", "--"]
        if self.prefix:
            args.append(self.prefix.rstrip("/"))
        res = self.run(args)
        out = set()
        for raw in res.stdout.split(b"\x00"):
            if raw:
                rel = self.to_root_rel(raw.decode("utf-8", "surrogateescape"))
                if rel:
                    out.add(rel)
        return sorted(out)

    def tree_entries(self, rev: str):
        """[(root_rel_path, blob_sha, size)] for regular files at a revision (symlinks and submodules skipped)."""
        res = self.run(["ls-tree", "-r", "-l", "-z", "--full-tree", "--end-of-options", rev])
        out = []
        skipped = 0
        for raw in res.stdout.split(b"\x00"):
            if not raw:
                continue
            meta, _, path = raw.partition(b"\t")
            parts = meta.split()
            if len(parts) < 4:
                continue
            mode, otype, sha, size = parts[0], parts[1], parts[2].decode("ascii"), parts[3]
            if otype != b"blob" or mode == b"120000":
                skipped += 1
                continue
            rel = self.to_root_rel(path.decode("utf-8", "surrogateescape"))
            if rel is None:
                continue
            try:
                n = int(size)
            except ValueError:
                n = 0
            out.append((rel, sha, n))
        return out, skipped

    def index_entries(self):
        res = self.run(["ls-files", "-s", "-z"])
        out = []
        for raw in res.stdout.split(b"\x00"):
            if not raw:
                continue
            meta, _, path = raw.partition(b"\t")
            parts = meta.split()
            if len(parts) < 3 or parts[0] in (b"120000", b"160000") or parts[2] != b"0":
                continue
            rel = self.to_root_rel(path.decode("utf-8", "surrogateescape"))
            if rel is None:
                continue
            out.append((rel, parts[1].decode("ascii"), -1))
        return out

    def index_flags(self):
        """Index entry flags from ``git ls-files -v -z`` (index only; reads no working-tree content).

        Returns {root_rel_path: {"skip_worktree": bool, "assume_unchanged": bool}}.
        """
        res = self.run(["ls-files", "-v", "-z"])
        out = {}
        for raw in res.stdout.split(b"\x00"):
            if len(raw) < 3 or raw[1:2] != b" ":
                continue
            tag = chr(raw[0])
            rel = self.to_root_rel(raw[2:].decode("utf-8", "surrogateescape"))
            if rel is None:
                continue
            out[rel] = {"skip_worktree": tag in "Ss", "assume_unchanged": tag.islower()}
        return out

    def check_attr(self, rels, attrs=("filter",)):
        """Attribute values for root-relative paths. Reads attributes only; runs no filter."""
        out = {}
        names = [self.to_top_rel(r) for r in rels if "\x00" not in r]
        if not names:
            return out
        payload = b"\x00".join(n.encode("utf-8", "surrogateescape") for n in names) + b"\x00"
        res = self.run(["check-attr", "-z", "--stdin"] + list(attrs), input_bytes=payload)
        fields = res.stdout.split(b"\x00")
        for i in range(0, len(fields) - 2, 3):
            path = self.to_root_rel(fields[i].decode("utf-8", "surrogateescape"))
            attr = fields[i + 1].decode("utf-8", "replace")
            value = fields[i + 2].decode("utf-8", "replace")
            if path is not None and value not in ("unspecified", "unset"):
                out.setdefault(path, {})[attr] = value
        return out

    def read_objects(self, object_names, max_bytes_each: int, max_total: int):
        """Read blobs with ``cat-file --batch``. Returns {name: bytes|None} (None = missing/too large)."""
        result = {}
        names = [n for n in object_names if "\n" not in n and "\r" not in n]
        for n in object_names:
            if n not in names:
                result[n] = None
        if not names:
            return result
        check = self.run(["cat-file", "--batch-check"], input_bytes=("\n".join(names) + "\n").encode("utf-8", "surrogateescape"))
        sizes = {}
        lines = check.stdout.decode("utf-8", "surrogateescape").split("\n")
        for name, line in zip(names, lines):
            parts = line.split()
            if len(parts) == 3 and parts[1] == "blob":
                try:
                    sizes[name] = int(parts[2])
                except ValueError:
                    result[name] = None
            else:
                result[name] = None
        wanted = []
        total = 0
        for name in names:
            size = sizes.get(name)
            if size is None:
                continue
            if size > max_bytes_each or total + size > max_total:
                result[name] = None
                continue
            total += size
            wanted.append(name)
        if not wanted:
            return result
        res = self.run(["cat-file", "--batch"], input_bytes=("\n".join(wanted) + "\n").encode("utf-8", "surrogateescape"),
                       max_output=total + 128 * len(wanted) + 4096)
        data = res.stdout
        pos = 0
        for name in wanted:
            nl = data.find(b"\n", pos)
            if nl < 0:
                result[name] = None
                break
            header = data[pos:nl].split()
            pos = nl + 1
            if len(header) != 3 or header[1] != b"blob":
                result[name] = None
                continue
            size = int(header[2])
            result[name] = data[pos:pos + size]
            pos += size + 1
        return result
