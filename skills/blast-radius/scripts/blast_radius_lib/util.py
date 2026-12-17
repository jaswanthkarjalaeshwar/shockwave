"""Small shared helpers: hashing, ids, time, atomic writes, JSONC, glob matching."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import tempfile


class UsageError(Exception):
    """Invalid command-line usage (exit code 2)."""


class BoundaryError(Exception):
    """An operation would cross a security or scope boundary (exit code 3)."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def stable_id(prefix: str, *parts: object) -> str:
    """Deterministic id: prefix plus the first 12 hex chars of sha256 over a stable key."""
    key = json.dumps(parts, sort_keys=True, ensure_ascii=True, default=str)
    return prefix + "-" + hashlib.sha256(key.encode("ascii")).hexdigest()[:12]


def iso_utc(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def deterministic_epoch() -> int:
    raw = os.environ.get("SOURCE_DATE_EPOCH", "0")
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def decode_text(data: bytes) -> str:
    """Decode untrusted bytes as UTF-8 with replacement; strip a UTF-8 BOM."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return data.decode("utf-8", errors="replace")


def looks_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def to_posix(path: str) -> str:
    return path.replace("\\", "/")


def check_output_path(path: str, overwrite: bool = False) -> None:
    target = os.path.abspath(path)
    if os.path.isdir(target):
        raise UsageError("output path is a directory: %s" % path)
    if os.path.lexists(target) and not overwrite:
        raise UsageError("refusing to overwrite existing file %s (pass --overwrite)" % path)
    if not os.path.isdir(os.path.dirname(target) or "."):
        raise UsageError("output directory does not exist: %s" % os.path.dirname(target))


def atomic_write_text(path: str, text: str, overwrite: bool = False) -> None:
    """Write text atomically (temp file in the same directory, then os.replace)."""
    check_output_path(path, overwrite)
    target = os.path.abspath(path)
    directory = os.path.dirname(target) or "."
    fd, tmp = tempfile.mkstemp(prefix=".br-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- JSONC

def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings (tsconfig style)."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def _depth_ok(obj: object, limit: int) -> bool:
    stack = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > limit:
            return False
        if isinstance(cur, dict):
            stack.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur)
    return True


def load_json_bounded(text: str, jsonc: bool = False, max_depth: int = 64):
    """Parse JSON (optionally JSONC) with a nesting cap. Returns None on any error."""
    try:
        if jsonc:
            text = strip_jsonc(text)
        value = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return None
    if not _depth_ok(value, max_depth):
        return None
    return value


# --------------------------------------------------------------------------- globs

_GLOB_CACHE: dict = {}


def glob_to_regex(pattern: str):
    """Translate a gitignore-like glob into a compiled regex over posix relative paths.

    Patterns without a slash match a basename at any depth; patterns with a slash are
    anchored at the repository root. ``**`` crosses directories; ``*`` and ``?`` do not.
    A match on a directory prefix also matches everything below it.
    """
    cached = _GLOB_CACHE.get(pattern)
    if cached is not None:
        return cached
    pat = to_posix(pattern.strip())
    anchored = "/" in pat.rstrip("/")
    pat = pat.strip("/")
    i, n = 0, len(pat)
    parts = []
    while i < n:
        c = pat[i]
        if c == "*":
            if i + 1 < n and pat[i + 1] == "*":
                if i + 2 < n and pat[i + 2] == "/":
                    parts.append("(?:.*/)?")
                    i += 3
                    continue
                parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
        elif c == "?":
            parts.append("[^/]")
        elif c == "[":
            j = pat.find("]", i + 1)
            if j < 0:
                parts.append(re.escape(c))
            else:
                body = pat[i + 1:j].replace("\\", "\\\\")
                if body.startswith("!"):
                    body = "^" + body[1:]
                parts.append("[" + body + "]")
                i = j
        else:
            parts.append(re.escape(c))
        i += 1
    core = "".join(parts)
    prefix = "^" if anchored else "^(?:.*/)?"
    compiled = re.compile(prefix + core + "(?:/.*)?$")
    _GLOB_CACHE[pattern] = compiled
    return compiled


def glob_match(path: str, pattern: str) -> bool:
    return bool(glob_to_regex(pattern).match(to_posix(path)))


def any_glob(path: str, patterns) -> bool:
    return any(glob_match(path, p) for p in patterns)
