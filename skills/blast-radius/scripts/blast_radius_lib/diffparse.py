"""Unified diff parsing (git and plain formats) and in-memory hunk application.

Handles renames, copies, deletions, new files, binary markers, mode changes, C-quoted
paths and ``\\ No newline at end of file``. Paths are validated as repository-relative;
unsafe paths are reported and skipped. Nothing is ever written to disk.
"""

from __future__ import annotations

import re

from .fsguard import validate_rel_path
from .util import BoundaryError

_HUNK_RE = re.compile(r"^@@+ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@+ ?(.*)$")
_DIFF_GIT_RE = re.compile(r"^diff --git (.+)$")


class Hunk:
    __slots__ = ("old_start", "old_len", "new_start", "new_len", "section", "lines")

    def __init__(self, old_start, old_len, new_start, new_len, section):
        self.old_start = old_start
        self.old_len = old_len
        self.new_start = new_start
        self.new_len = new_len
        self.section = section
        self.lines = []  # (tag, text) with tag in " -+"


class FileDiff:
    def __init__(self):
        self.old_path = None
        self.new_path = None
        self.status = "modified"
        self.old_mode = None
        self.new_mode = None
        self.similarity = None
        self.binary = False
        self.hunks = []
        self.header_line = 0
        self.malformed = False

    @property
    def path(self):
        return self.new_path if self.status != "deleted" else self.old_path

    def deleted_old_lines(self):
        out = set()
        for h in self.hunks:
            ln = h.old_start
            for tag, _ in h.lines:
                if tag == "-":
                    out.add(ln)
                    ln += 1
                elif tag == " ":
                    ln += 1
        return out

    def added_new_lines(self):
        out = set()
        for h in self.hunks:
            ln = h.new_start
            for tag, _ in h.lines:
                if tag == "+":
                    out.add(ln)
                    ln += 1
                elif tag == " ":
                    ln += 1
        return out

    def insertion_points_old(self):
        """Old-file line numbers adjacent to pure insertions (for mapping additions to old symbols)."""
        out = set()
        for h in self.hunks:
            if any(t == "+" for t, _ in h.lines) and not any(t == "-" for t, _ in h.lines):
                base = h.old_start if h.old_len == 0 else h.old_start
                out.add(max(1, base))
                out.add(base + 1)
        return out

    def changed_line_texts(self):
        return [(t, s) for h in self.hunks for t, s in h.lines if t in "+-"]

    def to_dict(self):
        return {
            "old_path": self.old_path, "new_path": self.new_path, "status": self.status,
            "old_mode": self.old_mode, "new_mode": self.new_mode, "similarity": self.similarity,
            "binary": self.binary, "hunks": len(self.hunks),
            "added_lines": sum(1 for h in self.hunks for t, _ in h.lines if t == "+"),
            "deleted_lines": sum(1 for h in self.hunks for t, _ in h.lines if t == "-"),
        }


def _unquote(path: str) -> str:
    """Decode a git C-quoted path ("a/foo\\tbar")."""
    if not (len(path) >= 2 and path[0] == '"' and path[-1] == '"'):
        return path
    body = path[1:-1]
    out = bytearray()
    i = 0
    simple = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92, '"': 34}
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
            if re.match(r"[0-7]{3}", body[i + 1:i + 4]):
                out.append(int(body[i + 1:i + 4], 8) & 0xFF)
                i += 4
                continue
        out.extend(c.encode("utf-8"))
        i += 1
    return out.decode("utf-8", "replace")


def _strip_prefix(path: str, prefix: str, strip: bool):
    path = path.split("\t")[0].rstrip() if not path.startswith('"') else path.rstrip()
    if path == "/dev/null":
        return None
    path = _unquote(path)
    if strip and path.startswith(prefix):
        return path[len(prefix):]
    return path


def _split_diff_git(rest: str):
    """Split 'a/x b/y' from a diff --git header (handles quotes and equal halves)."""
    rest = rest.strip()
    if rest.startswith('"'):
        m = re.match(r'^("(?:[^"\\]|\\.)*")\s+(.+)$', rest)
        if m:
            return _unquote(m.group(1)), _unquote(m.group(2).strip())
    if rest.endswith('"'):
        m = re.match(r'^(.+?)\s+("(?:[^"\\]|\\.)*")$', rest)
        if m:
            return m.group(1), _unquote(m.group(2))
    # Equal halves: "a/<p> b/<p>"
    n = len(rest)
    if n % 2 == 1:
        half = (n - 1) // 2
        left, right = rest[:half], rest[half + 1:]
        if left[2:] == right[2:] and rest[half] == " ":
            return left, right
    parts = rest.split(" b/", 1)
    if len(parts) == 2:
        return parts[0], "b/" + parts[1]
    return None, None


def parse_unified_diff(text: str, max_files: int = 20000, max_lines: int = 2_000_000):
    """Parse a unified diff. Returns (files, problems) where problems are (kind, detail) tuples."""
    files = []
    problems = []
    lines = text.splitlines()
    if len(lines) > max_lines:
        problems.append(("budget", "diff truncated at %d lines" % max_lines))
        lines = lines[:max_lines]
    cur = None
    hunk = None
    old_rem = new_rem = 0
    git_style = False
    i = 0
    n = len(lines)

    def finish():
        nonlocal cur
        if cur is not None:
            files.append(cur)
        cur = None

    while i < n:
        line = lines[i]
        if hunk is not None and (old_rem > 0 or new_rem > 0):
            tag = line[:1] if line else " "
            body = line[1:] if line else ""
            if tag == " ":
                hunk.lines.append((" ", body))
                old_rem -= 1
                new_rem -= 1
                i += 1
                continue
            if tag == "-":
                hunk.lines.append(("-", body))
                old_rem -= 1
                i += 1
                continue
            if tag == "+":
                hunk.lines.append(("+", body))
                new_rem -= 1
                i += 1
                continue
            if tag == "\\":
                i += 1
                continue
            problems.append(("malformed_hunk", "hunk ended early near diff line %d (header counts do not match "
                                                 "its lines)" % (i + 1)))
            if cur is not None:
                cur.malformed = True
            hunk = None
            old_rem = new_rem = 0
            continue
        if line.startswith("\\"):
            i += 1
            continue
        m = _DIFF_GIT_RE.match(line)
        if m:
            finish()
            if len(files) >= max_files:
                problems.append(("budget", "diff truncated at %d files" % max_files))
                break
            cur = FileDiff()
            cur.header_line = i + 1
            git_style = True
            a, b = _split_diff_git(m.group(1))
            if a and b:
                cur.old_path = a[2:] if a.startswith("a/") else a
                cur.new_path = b[2:] if b.startswith("b/") else b
            hunk = None
            i += 1
            continue
        if line.startswith("--- ") and i + 1 < n and lines[i + 1].startswith("+++ "):
            if cur is None or cur.hunks or not git_style:
                finish()
                cur = FileDiff()
                cur.header_line = i + 1
                git_style = False
            old_raw = line[4:]
            new_raw = lines[i + 1][4:]
            old_ok = old_raw.startswith(("a/", '"a/')) or old_raw.startswith("/dev/null")
            new_ok = new_raw.startswith(("b/", '"b/')) or new_raw.startswith("/dev/null")
            strip = git_style or (old_ok and new_ok)
            old_p = _strip_prefix(old_raw, "a/", strip)
            new_p = _strip_prefix(new_raw, "b/", strip)
            if old_p is None and new_p is not None:
                cur.status = "added"
                cur.new_path = new_p
                cur.old_path = None
            elif new_p is None and old_p is not None:
                cur.status = "deleted"
                cur.old_path = old_p
                cur.new_path = None
            elif old_p is not None and new_p is not None:
                if cur.status not in ("renamed", "copied") or not cur.old_path:
                    cur.old_path = old_p
                if cur.status not in ("renamed", "copied") or not cur.new_path:
                    cur.new_path = new_p
            i += 2
            continue
        hm = _HUNK_RE.match(line)
        if hm and cur is not None:
            hunk = Hunk(int(hm.group(1)), int(hm.group(2) if hm.group(2) is not None else 1),
                        int(hm.group(3)), int(hm.group(4) if hm.group(4) is not None else 1), hm.group(5)[:200])
            old_rem, new_rem = hunk.old_len, hunk.new_len
            cur.hunks.append(hunk)
            i += 1
            continue
        if cur is not None:
            if line.startswith("new file mode "):
                cur.status = "added"
                cur.new_mode = line[14:].strip()
                cur.old_path = None
            elif line.startswith("deleted file mode "):
                cur.status = "deleted"
                cur.old_mode = line[18:].strip()
                cur.new_path = None
            elif line.startswith("old mode "):
                cur.old_mode = line[9:].strip()
                if cur.status == "modified":
                    cur.status = "mode_change"
            elif line.startswith("new mode "):
                cur.new_mode = line[9:].strip()
            elif line.startswith("rename from "):
                cur.status = "renamed"
                cur.old_path = _unquote(line[12:])
            elif line.startswith("rename to "):
                cur.status = "renamed"
                cur.new_path = _unquote(line[10:])
            elif line.startswith("copy from "):
                cur.status = "copied"
                cur.old_path = _unquote(line[10:])
            elif line.startswith("copy to "):
                cur.status = "copied"
                cur.new_path = _unquote(line[8:])
            elif line.startswith("similarity index "):
                try:
                    cur.similarity = int(line[17:].strip().rstrip("%"))
                except ValueError:
                    pass
            elif line.startswith("Binary files ") or line.startswith("GIT binary patch"):
                cur.binary = True
        i += 1
    if hunk is not None and (old_rem > 0 or new_rem > 0) and cur is not None:
        cur.malformed = True
        problems.append(("malformed_hunk", "input ended inside a hunk (%d old and %d new lines missing)" % (old_rem, new_rem)))
    finish()
    if not files and text.strip():
        problems.append(("not_a_diff", "input contains no unified diff file headers or hunks"))

    safe = []
    for fd in files:
        if fd.status == "mode_change" and fd.hunks:
            fd.status = "modified"
        try:
            if fd.old_path is not None:
                fd.old_path = validate_rel_path(fd.old_path)
            if fd.new_path is not None:
                fd.new_path = validate_rel_path(fd.new_path)
        except BoundaryError as exc:
            problems.append(("unsafe_path", str(exc)))
            continue
        if fd.old_path is None and fd.new_path is None:
            problems.append(("malformed_file", "file entry without paths near diff line %d" % fd.header_line))
            continue
        if fd.status == "modified" and fd.old_path and fd.new_path and fd.old_path != fd.new_path:
            fd.status = "renamed"
        safe.append(fd)
    return safe, problems


class ApplyError(Exception):
    pass


def split_lines(text: str):
    lines = text.replace("\r\n", "\n").split("\n") if text else []
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _context_counts(h):
    lead = 0
    for t, _ in h.lines:
        if t != " ":
            break
        lead += 1
    trail = 0
    for t, _ in reversed(h.lines):
        if t != " ":
            break
        trail += 1
    return lead, trail


def _anchored(h, pos, length, total):
    """Hunks with less context on one side sit at the start or end of the file (as diff generates them)."""
    lead, trail = _context_counts(h)
    if lead == trail:
        return True
    if trail < lead and pos + length != total:
        return False
    if lead < trail and pos != 0:
        return False
    return True


def side_matches(lines, h, side):
    """True/False when the hunk's old or new side is (not) at its stated position; None if that side is empty."""
    keep = " -" if side == "old" else " +"
    pre = [s for t, s in h.lines if t in keep]
    if not pre:
        return None
    pos = (h.old_start if side == "old" else h.new_start) - 1
    if pos < 0 or pos + len(pre) > len(lines):
        return False
    if [x.rstrip("\r") for x in lines[pos:pos + len(pre)]] != [x.rstrip("\r") for x in pre]:
        return False
    return _anchored(h, pos, len(pre), len(lines))


def verify_modified(fd, text):
    """Classify a modified file against current text: applied, proposed, ambiguous or mismatch.

    A side counts as evidence only when it is non-empty; matching is exact (no fuzz) and anchored.
    """
    lines = split_lines(text)
    a_ok = a_fail = p_ok = p_fail = 0
    for h in fd.hunks:
        r = side_matches(lines, h, "new")
        if r is True:
            a_ok += 1
        elif r is False:
            a_fail += 1
        r = side_matches(lines, h, "old")
        if r is True:
            p_ok += 1
        elif r is False:
            p_fail += 1
    applied = a_fail == 0 and (a_ok > 0 or p_fail > 0)
    proposed = p_fail == 0 and (p_ok > 0 or a_fail > 0)
    if applied and proposed:
        return "ambiguous"
    if applied:
        return "applied"
    if proposed:
        return "proposed"
    return "mismatch"


def apply_hunks(text: str, fd: FileDiff, reverse: bool = False) -> str:
    """Apply (or reverse-apply) a file's hunks exactly at their stated positions, with git-style anchoring.

    Raises ApplyError when any hunk does not match. Nothing is written to disk.
    """
    if fd.binary:
        raise ApplyError("binary diff")
    crlf = "\r\n" in (text or "")
    lines = split_lines(text or "")
    offset = 0
    for h in fd.hunks:
        if reverse:
            before = [s for t, s in h.lines if t in " +"]
            after = [s for t, s in h.lines if t in " -"]
            start, length = h.new_start, h.new_len
        else:
            before = [s for t, s in h.lines if t in " -"]
            after = [s for t, s in h.lines if t in " +"]
            start, length = h.old_start, h.old_len
        pos = (start - 1 if length > 0 else start) + offset
        if pos < 0 or pos + len(before) > len(lines):
            raise ApplyError("hunk at line %d is outside the file" % start)
        if [x.rstrip("\r") for x in lines[pos:pos + len(before)]] != [b.rstrip("\r") for b in before]:
            raise ApplyError("hunk at line %d does not match" % start)
        if before and not _anchored(h, pos, len(before), len(lines)):
            raise ApplyError("hunk at line %d is not anchored where its context requires" % start)
        lines[pos:pos + len(before)] = after
        offset += len(after) - len(before)
    eol = "\r\n" if crlf else "\n"
    return eol.join(lines) + (eol if lines else "")
