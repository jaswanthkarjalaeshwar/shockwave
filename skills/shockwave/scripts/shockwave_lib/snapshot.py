"""Repository states ("snapshots"): the working tree, a git revision, the git index, or an
in-memory overlay (for diff files). All expose the same listing and bulk-read interface."""

from __future__ import annotations

from .fsguard import path_exclusion, sensitive_reason
from .util import any_glob


def _policy_reason(rel, excludes):
    reason = sensitive_reason(rel) or path_exclusion(rel)
    if reason is None and excludes and any_glob(rel, excludes):
        reason = "user_excluded"
    return reason


class Snapshot:
    kind = "abstract"

    def __init__(self, label):
        self.label = label

    def entries(self):
        """[(rel, size, reason)] where reason is None for analysable files."""
        raise NotImplementedError

    def read_many(self, rels, max_file, max_total):
        raise NotImplementedError


class EmptySnapshot(Snapshot):
    kind = "empty"

    def entries(self):
        return []

    def read_many(self, rels, max_file, max_total):
        return {r: (None, "missing") for r in rels}


class FsSnapshot(Snapshot):
    kind = "worktree"

    def __init__(self, root, listing=None, excludes=(), skip_abs=(), label="working tree"):
        super().__init__(label)
        self.root = root
        self.listing = listing
        self.excludes = list(excludes)
        self.skip_abs = list(skip_abs)
        self._entries = None

    def entries(self):
        if self._entries is not None:
            return self._entries
        out = []
        if self.listing is None:
            for rel, size, reason in self.root.walk(self.excludes, self.skip_abs):
                out.append((rel, size, reason))
        else:
            from .fsguard import is_link_stat
            import os as _os
            import stat as _stat
            parent_ok = {}
            for rel in self.listing:
                reason = _policy_reason(rel, self.excludes)
                st = self.root.lstat(rel)
                if st is None:
                    continue
                parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
                if parent not in parent_ok:
                    parent_ok[parent] = (not parent) or self.root.contains(_os.path.dirname(self.root.abs(rel)))
                if reason is None:
                    if not parent_ok[parent]:
                        reason = "outside_root"
                    elif is_link_stat(st):
                        reason = "symlink"
                    elif not _stat.S_ISREG(st.st_mode):
                        reason = "special_file"
                out.append((rel, st.st_size if st else 0, reason))
        self._entries = out
        return out

    def read_many(self, rels, max_file, max_total):
        result = {}
        total = 0
        for rel in rels:
            if total >= max_total:
                result[rel] = (None, "budget_total_bytes")
                continue
            data, reason = self.root.safe_read(rel, max_file)
            if data is not None:
                total += len(data)
            result[rel] = (data, reason)
        return result


class GitSnapshot(Snapshot):
    kind = "revision"

    def __init__(self, git, rev=None, excludes=(), label=None):
        super().__init__(label or (rev or "index"))
        self.git = git
        self.rev = rev
        self.excludes = list(excludes)
        self._entries = None
        self._sha = {}
        self.skipped_links = 0

    def entries(self):
        if self._entries is not None:
            return self._entries
        if self.rev is None:
            raw = self.git.index_entries()
            skipped = 0
        else:
            raw, skipped = self.git.tree_entries(self.rev)
        self.skipped_links = skipped
        out = []
        for rel, sha, size in raw:
            self._sha[rel] = sha
            out.append((rel, size, _policy_reason(rel, self.excludes)))
        self._entries = out
        return out

    def read_many(self, rels, max_file, max_total):
        self.entries()
        names = []
        result = {}
        for rel in rels:
            sha = self._sha.get(rel)
            if sha is None:
                result[rel] = (None, "missing")
            else:
                names.append(sha)
        blobs = self.git.read_objects(sorted(set(names)), max_file, max_total) if names else {}
        for rel in rels:
            if rel in result:
                continue
            data = blobs.get(self._sha[rel])
            result[rel] = (data, None if data is not None else "too_large_or_budget")
        return result

    def sha_of(self, rel):
        self.entries()
        return self._sha.get(rel)


class OverlaySnapshot(Snapshot):
    """A base snapshot with some files replaced, added (bytes) or deleted (None)."""

    kind = "overlay"

    def __init__(self, base, overrides, label):
        super().__init__(label)
        self.base = base
        self.overrides = dict(overrides)

    def entries(self):
        out = []
        seen = set()
        for rel, size, reason in self.base.entries():
            seen.add(rel)
            if rel in self.overrides:
                data = self.overrides[rel]
                if data is None:
                    continue
                out.append((rel, len(data), reason))
            else:
                out.append((rel, size, reason))
        for rel, data in sorted(self.overrides.items()):
            if rel not in seen and data is not None:
                out.append((rel, len(data), _policy_reason(rel, getattr(self.base, "excludes", ()))))
        return out

    def read_many(self, rels, max_file, max_total):
        result = {}
        rest = []
        for rel in rels:
            if rel in self.overrides:
                data = self.overrides[rel]
                result[rel] = (data, None) if data is not None and len(data) <= max_file else (None, "missing" if data is None else "too_large")
            else:
                rest.append(rel)
        if rest:
            result.update(self.base.read_many(rest, max_file, max_total))
        return result
