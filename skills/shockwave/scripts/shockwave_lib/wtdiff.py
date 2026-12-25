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
from bisect import bisect_left
from collections import Counter
from heapq import heapify, heappop, heappush
from itertools import accumulate

from .diffparse import FileDiff, Hunk
from .fsguard import is_link_stat, path_exclusion, sensitive_reason
from .gitio import blob_id
from .util import any_glob, decode_text, looks_binary

_WORK = 10_000_000  # so many steps, about a second, go into comparing one file in the exact way


def _lines(data: bytes):
    text = decode_text(data).replace("\r\n", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _shared(old, new, work=_WORK):
    """What both versions have in the same order: [(line in ``old``, line in ``new``, how many)].

    difflib finds that best, but would need hours when thousands of lines look the same, as ``},``
    in a lock file. When it needs more than ``work`` steps, the file is first divided at the lines
    that occur only once, until the parts are small.
    """
    counts, matcher = Counter(new), difflib.SequenceMatcher(None, old, new, autojunk=False)
    steps = [0, *accumulate(1 + counts[line] for line in old)]
    for divide in (False, True):
        small = work // 1000 if divide else work
        todo, found, left, complete = [(0, len(old), 0, len(new))], [], work, True
        while todo and (complete or divide):
            a, b, c, d = todo.pop()
            cost, search, blocks = steps[b] - steps[a], 4 * (b - a + d - c), []
            if cost > small or divide:
                search = search if cost > small and search <= left else 0
                blocks = [block for block in _divided(old, new, a, b, c, d, search) if block[2]]
                left -= search
            if not blocks and cost <= left:
                block = tuple(matcher.find_longest_match(a, b, c, d))
                blocks = [block] if block[2] else []
                left -= cost
            elif not blocks:
                complete = False
            for i, j, size in [*blocks, (b, d, 0)] if blocks else ():
                if a < i and c < j:
                    todo.append((a, i, c, j))
                a, c = i + size, j + size
            found += blocks
        if complete:
            break
    return sorted(found)


def _divided(old, new, a, b, c, d, search):
    """The same for one part: how it begins and ends and, with ``search``, the lines that each version has only once there."""
    first = last = 0
    while a + first < b and c + first < d and old[a + first] == new[c + first]:
        first += 1
    while a + first < b - last and c + first < d - last and old[b - last - 1] == new[d - last - 1]:
        last += 1
    ends, rows, once = [], [], []
    if search:
        here, there = Counter(old[a + first:b - last]), Counter(new[c + first:d - last])
        at = {line: j for j, line in enumerate(new[c + first:d - last], c + first) if there[line] == 1}
        for i in range(a + first, b - last):  # the longest row of them with the same order in both
            j = at.get(old[i]) if here[old[i]] == 1 else None
            if j is not None:
                k = bisect_left(ends, j)
                ends[k:k + 1], rows[k:k + 1] = [j], [(i, j, rows[k - 1] if k else None)]
        row = rows[-1] if rows else None
        while row:
            once.append((row[0], row[1], 1))
            row = row[2]
    return [(a, c, first), *reversed(once), (b - last, d - last, last)]


def _similar(old, new):
    """{old path: new path} for files that share at least half of their lines, the most similar first.

    How many lines two files share in any order is quick to tell and never less than what they share
    in the same order. So only pairs that can still be the most similar ones are compared exactly.
    """
    counts = {rel: Counter(lines) for rel, lines in [*old.items(), *new.items()]}
    work = min(_WORK, 5 * _WORK // (len(old) * len(new)))

    def alike(same, o, n):
        return 2 * same / max(1, len(old[o]) + len(new[n]))

    pairs = [(o, n) for o in old for n in new if o.rsplit(".", 1)[-1] == n.rsplit(".", 1)[-1]]
    queue = [(-alike(sum((counts[o] & counts[n]).values()), o, n), False, o, n) for o, n in pairs]
    queue, found = [entry for entry in queue if entry[0] <= -0.5], {}
    heapify(queue)
    while queue:
        _value, exact, o, n = heappop(queue)
        if o in found or n in found.values():
            continue
        if exact:
            found[o] = n
            continue
        ratio = alike(sum(size for _i, _j, size in _shared(old[o], new[n], work)), o, n)
        if ratio >= 0.5:
            heappush(queue, (-ratio, True, o, n))
    return found


def make_hunks(old_lines, new_lines):
    """Zero-context hunks (like ``git diff -U0``) from two line lists."""
    hunks, i1, j1 = [], 0, 0
    for i2, j2, size in [*_shared(old_lines, new_lines), (len(old_lines), len(new_lines), 0)]:
        old_len, new_len = i2 - i1, j2 - j1
        if old_len or new_len:
            h = Hunk(i1 + 1 if old_len else i1, old_len, j1 + 1 if new_len else j1, new_len, "")
            h.lines = [("-", x) for x in old_lines[i1:i2]] + [("+", x) for x in new_lines[j1:j2]]
            hunks.append(h)
        i1, j1 = i2 + size, j2 + size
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
        renamed.update(_similar({rel: _lines(old_content[rel]) for rel in rest_old},
                                {rel: _lines(new_content[rel]) for rel in rest_new}))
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
