"""Working-tree comparisons computed in Python.

``git diff`` and ``git status`` against the working tree can run repository-configured filter
drivers (clean/smudge/process) on working-tree files. Predicting whether git will do so means
re-implementing git's attribute lookup, which is fragile. So for ``--worktree`` and
``--unstaged`` no git command ever reads working-tree content:

- the base side comes from ``git ls-files -s -z`` (index) or ``git ls-tree`` (HEAD) and raw blobs
  from ``git cat-file --batch`` (no ``--filters``, no ``--textconv``);
- working-tree files are read directly through the filesystem guard;
- untracked files come from ``git ls-files --others --exclude-standard -z`` (a listing only);
- a file is modified when its git blob id differs from the recorded one and its content still
  differs after CRLF normalization (so ``core.autocrlf`` checkouts do not show as changed).

``git check-attr`` (which only reports attributes) annotates filtered paths in coverage notes.
"""

from __future__ import annotations

import difflib
import stat

from .diffparse import FileDiff, Hunk
from .fsguard import is_link_stat, path_exclusion, sensitive_reason
from .gitio import blob_id
from .util import any_glob, decode_text, looks_binary


def _lines(data: bytes):
    text = decode_text(data).replace("\r\n", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def make_hunks(old_lines, new_lines):
    """Zero-context hunks (like ``git diff -U0``) from two line lists."""
    big = len(old_lines) * len(new_lines) > 40_000_000
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=big)
    hunks = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        old_len, new_len = i2 - i1, j2 - j1
        h = Hunk(i1 + 1 if old_len else i1, old_len, j1 + 1 if new_len else j1, new_len, "")
        h.lines = [("-", x) for x in old_lines[i1:i2]] + [("+", x) for x in new_lines[j1:j2]]
        hunks.append(h)
    return hunks


def _norm(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _filediff(status, old_path, new_path, old_data=None, new_data=None):
    fd = FileDiff()
    fd.status = status
    fd.old_path = old_path
    fd.new_path = new_path
    if old_data is not None and new_data is not None:
        if looks_binary(old_data) or looks_binary(new_data):
            fd.binary = True
        else:
            fd.hunks = make_hunks(_lines(old_data), _lines(new_data))
    return fd


def compute(git, root, mode, excludes, max_file_bytes, max_total_bytes):
    """Return (filediffs, info). ``mode`` is ``worktree`` (HEAD vs files) or ``unstaged`` (index vs files)."""
    info = {"notes": [], "partial": [], "eol_only": 0, "not_compared": [], "skipped_sensitive": 0,
            "filtered_paths": [], "renames": 0}
    if mode == "worktree":
        base = git.tree_entries(git.head)[0] if git.head else []
        listing = set(git.listed_files())
    else:
        base = git.index_entries()
        listing = {rel for rel, _sha, _size in base}
    base_map = {rel: sha for rel, sha, _size in base}
    # Honour git's own index flags: skip-worktree (sparse checkout) and assume-unchanged entries are not
    # compared with the working tree, exactly as git does. In --worktree mode a staged change to such an
    # entry (index differs from HEAD) is still reported, using the index blob.
    flags = git.index_flags()
    frozen = {rel for rel, f in flags.items() if f["skip_worktree"] or f["assume_unchanged"]}
    info["skip_worktree"] = sum(1 for f in flags.values() if f["skip_worktree"])
    info["assume_unchanged"] = sum(1 for f in flags.values() if f["assume_unchanged"] and not f["skip_worktree"])
    index_sha = {}
    if mode == "worktree" and frozen:
        index_sha = {rel: sha for rel, sha, _size in git.index_entries()}
    staged_frozen = []

    def excluded(rel):
        reason = sensitive_reason(rel) or path_exclusion(rel)
        if reason is None and excludes and any_glob(rel, excludes):
            reason = "user_excluded"
        return reason

    added, deleted, modified = [], [], []
    new_data = {}
    total = 0
    budget_hit = False
    for rel in sorted(set(base_map) | listing):
        reason = excluded(rel)
        if reason:
            if reason in ("credential_store", "credential_file", "key_material", "env_file"):
                info["skipped_sensitive"] += 1
            continue
        if rel in frozen:
            if mode == "worktree" and rel in index_sha and index_sha[rel] != base_map.get(rel):
                staged_frozen.append(rel)
            continue
        st = root.lstat(rel)
        exists = st is not None and stat.S_ISREG(st.st_mode) and not is_link_stat(st)
        if rel in base_map and not exists:
            deleted.append(rel)
            continue
        if rel not in base_map:
            if exists and mode == "worktree":
                added.append(rel)
            continue
        if budget_hit:
            info["not_compared"].append((rel, "budget_total_bytes"))
            continue
        data, why = root.safe_read(rel, max_file_bytes)
        if data is None:
            info["not_compared"].append((rel, why or "unreadable"))
            continue
        total += len(data)
        if total > max_total_bytes:
            budget_hit = True
        sha = base_map[rel]
        if blob_id(data, len(sha)) == sha:
            continue
        new_data[rel] = data
        modified.append(rel)
    if budget_hit:
        info["partial"].append("total byte budget reached while comparing working-tree files (--max-total-bytes)")
    if info["not_compared"]:
        info["partial"].append("%d tracked file(s) could not be compared with the working tree (too large or "
                               "unreadable)" % len(info["not_compared"]))
    wanted = sorted({base_map[r] for r in modified + deleted} | {base_map[r] for r in staged_frozen if r in base_map}
                    | {index_sha[r] for r in staged_frozen})
    blobs = git.read_objects(wanted, max_file_bytes, max_total_bytes) if wanted else {}
    diffs = []
    for rel in staged_frozen:
        new = blobs.get(index_sha[rel])
        if rel not in base_map:
            diffs.append(_filediff("added", None, rel))
            continue
        old = blobs.get(base_map[rel])
        if old is None or new is None:
            fd = _filediff("modified", rel, rel)
            fd.binary = True
            diffs.append(fd)
        elif _norm(old) != _norm(new):
            diffs.append(_filediff("modified", rel, rel, old, new))
    for rel in modified:
        old = blobs.get(base_map[rel])
        new = new_data[rel]
        if old is None:
            info["not_compared"].append((rel, "base blob too large"))
            fd = _filediff("modified", rel, rel)
            fd.binary = True
            diffs.append(fd)
            continue
        if _norm(old) == _norm(new):
            info["eol_only"] += 1
            continue
        diffs.append(_filediff("modified", rel, rel, old, new))
    # renames: exact content first, then line similarity (git's default threshold is 50%)
    old_content = {rel: blobs.get(base_map[rel]) for rel in deleted}
    new_content = {}
    for rel in added:
        data, _why = root.safe_read(rel, max_file_bytes)
        new_content[rel] = data
    by_hash = {}
    for rel in added:
        data = new_content.get(rel)
        if data is not None:
            by_hash.setdefault(_norm(data), []).append(rel)
    renamed = {}
    for rel in deleted:
        data = old_content.get(rel)
        if data is None:
            continue
        cands = [c for c in by_hash.get(_norm(data), []) if c not in renamed.values()]
        if cands:
            renamed[rel] = sorted(cands, key=lambda c: (c.rsplit(".", 1)[-1] != rel.rsplit(".", 1)[-1], c))[0]
    rest_old = [r for r in deleted if r not in renamed and old_content.get(r) is not None and not looks_binary(old_content[r])]
    rest_new = [r for r in added if r not in renamed.values() and new_content.get(r) is not None
                and not looks_binary(new_content[r])]
    if rest_old and rest_new and len(rest_old) * len(rest_new) <= 2500:
        scored = []
        for o in rest_old:
            ol = _lines(old_content[o])
            for n in rest_new:
                if o.rsplit(".", 1)[-1] != n.rsplit(".", 1)[-1]:
                    continue
                m = difflib.SequenceMatcher(None, ol, _lines(new_content[n]), autojunk=False)
                if m.quick_ratio() < 0.5:
                    continue
                ratio = m.ratio()
                if ratio >= 0.5:
                    scored.append((-ratio, o, n))
        used_new = set()
        for _neg, o, n in sorted(scored):
            if o in renamed or n in used_new:
                continue
            renamed[o] = n
            used_new.add(n)
    for o, n in sorted(renamed.items()):
        fd = _filediff("renamed", o, n, old_content[o], new_content[n])
        fd.similarity = 100 if _norm(old_content[o]) == _norm(new_content[n]) else None
        diffs.append(fd)
        info["renames"] += 1
    for rel in deleted:
        if rel not in renamed:
            diffs.append(_filediff("deleted", rel, None))
    taken = set(renamed.values())
    for rel in added:
        if rel not in taken:
            diffs.append(_filediff("added", None, rel))
    diffs.sort(key=lambda fd: (fd.new_path or fd.old_path))
    changed = sorted({p for fd in diffs for p in (fd.old_path, fd.new_path) if p})
    if changed and git.filter_names is not None:
        try:
            attrs = git.check_attr(changed, ("filter",))
        except Exception:  # noqa: BLE001 - annotation only
            attrs = {}
        info["filtered_paths"] = sorted(attrs)
    if info["filtered_paths"]:
        info["notes"].append("%d changed file(s) carry a git filter attribute (for example LFS); they were compared as "
                             "stored bytes without running the filter: %s" % (len(info["filtered_paths"]),
                                                                                ", ".join(info["filtered_paths"][:5])))
    if info["skip_worktree"]:
        info["notes"].append("%d index entr(y/ies) are skip-worktree (sparse checkout); like git, their working-tree "
                             "state was not compared and they are not indexed from disk" % info["skip_worktree"])
    if info["assume_unchanged"]:
        info["notes"].append("%d file(s) are marked assume-unchanged in the index; like git, their working-tree "
                             "content was not compared" % info["assume_unchanged"])
    if info["eol_only"]:
        info["notes"].append("%d file(s) differ from git's copy only in line endings and were treated as unchanged"
                             % info["eol_only"])
    if info["skipped_sensitive"]:
        info["notes"].append("%d credential or .env file(s) were not compared (never read)" % info["skipped_sensitive"])
    info["notes"].append("working-tree changes computed without running git on working-tree content; file mode "
                         "(permission) changes are not detected in this mode")
    return diffs, info
