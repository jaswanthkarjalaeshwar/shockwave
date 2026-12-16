"""Hardened, read-only git access.

Every invocation uses ``git --no-pager`` with configuration overrides that disable
fsmonitor, hooks, external diff, pagers, signature display and all network protocols,
and a minimal environment. ``--no-ext-diff --no-textconv`` are passed to diff commands.
A preflight reads ``git config --list --show-origin --show-scope`` (reading config runs
nothing) and records repository-controlled dangerous keys as security events. If a
repository-scope filter driver is referenced by attributes, comparisons that involve the
working tree are refused unless ``--trust-repo-config`` is given.
"""

from __future__ import annotations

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


def git_available() -> bool:
    return shutil.which("git") is not None


def _git_env():
    keep = ("PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR",
            "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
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
        self.worktree_blocked = None  # reason string when worktree comparisons are refused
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
                self.events.append({"kind": "git_dir_redirect", "action": "flagged",
                                    "detail": "the git directory lies outside the work tree and is not a linked worktree or submodule"})
                self.worktree_blocked = "git directory redirected outside the repository"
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
                entries.append((scope, origin, key.lower(), value))
                i += 3
        except GitError:
            try:
                res = self.run(["config", "--list", "--show-origin", "-z"])
                fields = res.stdout.split(b"\x00")
                for i in range(0, len(fields) - 1, 2):
                    origin = fields[i].decode("utf-8", "replace")
                    key, _, value = fields[i + 1].decode("utf-8", "replace").partition("\n")
                    scope = "local" if ".git/config" in origin.replace("\\", "/") else "global"
                    entries.append((scope, origin, key.lower(), value))
            except GitError as exc:
                self.notes.append("could not read git configuration: %s" % exc)
                return
        repo_filters = set()
        for scope, origin, key, _value in entries:
            reason = _DANGEROUS_EXACT.get(key)
            if reason is None:
                for pattern, why in _DANGEROUS_PATTERNS:
                    if pattern.match(key):
                        reason = why
                        break
            if reason is None:
                continue
            if scope not in ("local", "worktree"):
                continue
            if key.startswith("filter."):
                repo_filters.add(key.split(".")[1])
                continue
            action = "neutralized"
            if key == "core.worktree":
                action = "blocked"
                self.blocked = "repository config sets core.worktree"
            elif key == "core.attributesfile":
                action = "flagged"
                self.worktree_blocked = self.worktree_blocked or "repository config sets core.attributesFile"
            self.events.append({"kind": "dangerous_git_config", "action": action,
                                "detail": "repository-scope config key %s (%s)" % (key, reason)})
        if repo_filters:
            referenced = self._attributes_reference(git_dir, repo_filters)
            for name in sorted(repo_filters):
                if name in referenced:
                    self.worktree_blocked = self.worktree_blocked or (
                        "repository-scope filter driver '%s' is referenced by .gitattributes" % name)
                    self.events.append({"kind": "dangerous_git_config", "action": "blocked",
                                        "detail": "filter driver '%s' defined in repository config and referenced by "
                                                  "attributes; working-tree comparisons refused" % name})
                else:
                    self.events.append({"kind": "dangerous_git_config", "action": "neutralized",
                                        "detail": "filter driver '%s' defined in repository config but not referenced "
                                                  "by attributes" % name})

    def _attributes_reference(self, git_dir, names):
        found = set()
        texts = []
        try:
            res = self.run(["ls-files", "-z", "--", ".gitattributes", ":(glob)**/.gitattributes"])
            for raw in res.stdout.split(b"\x00"):
                rel = raw.decode("utf-8", "replace")
                if not rel:
                    continue
                path = os.path.join(self.top, *rel.split("/"))
                try:
                    if os.path.islink(path) or os.path.getsize(path) > 1 << 20:
                        continue
                    with open(path, "rb") as fh:
                        texts.append(fh.read(1 << 20).decode("utf-8", "replace"))
                except OSError:
                    continue
        except GitError:
            pass
        info = os.path.join(git_dir, "info", "attributes")
        try:
            if os.path.isfile(info) and not os.path.islink(info):
                with open(info, "rb") as fh:
                    texts.append(fh.read(1 << 20).decode("utf-8", "replace"))
        except OSError:
            pass
        for text in texts:
            for m in re.finditer(r"(?:^|\s)filter=([^\s]+)", text):
                if m.group(1) in names:
                    found.add(m.group(1))
        return found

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
