"""Collects per-file facts for a snapshot under explicit budgets.

Files are listed, classified (excluded, no adapter, parse), read in bulk with per-file and
total byte caps, checked for binary/generated/minified content, and passed to adapters.
Budgets that are hit produce explicit partial-coverage reasons, never silent truncation.
"""

from __future__ import annotations

import time
from collections import defaultdict

from . import adapters
from .util import decode_text, looks_binary, sha256_bytes, sha256_text


class Budgets:
    def __init__(self, max_files=20000, max_file_bytes=1 << 20, max_total_bytes=128 << 20, timeout=300.0):
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.timeout = timeout
        self.start = time.monotonic()

    def expired(self):
        return self.timeout and (time.monotonic() - self.start) > self.timeout

    def as_dict(self):
        return {"max_files": self.max_files, "max_file_bytes": self.max_file_bytes,
                "max_total_bytes": self.max_total_bytes, "timeout_s": self.timeout}


class Index:
    def __init__(self, label):
        self.label = label
        self.records = {}
        self.facts = {}
        self.texts = {}
        self.skipped = defaultdict(list)
        self.excluded_dirs = defaultdict(list)
        self.parse_errors = []
        self.partial_reasons = []
        self.bytes_read = 0
        self.files_read = 0
        self.cache_stats = {"hits": 0, "misses": 0, "discarded": 0, "written": 0}

    def fingerprint(self):
        parts = []
        for rel in sorted(self.records):
            rec = self.records[rel]
            parts.append(rel + "\x00" + (rec.get("sha256") or "size:%s" % rec.get("size")))
        return sha256_text("\n".join(parts))

    def lines(self, rel):
        text = self.texts.get(rel)
        return text.split("\n") if text is not None else None

    def coverage_summary(self):
        skipped = []
        for reason in sorted(self.skipped):
            paths = self.skipped[reason]
            skipped.append({"reason": reason, "count": len(paths), "examples": sorted(paths)[:5]})
        for reason in sorted(self.excluded_dirs):
            dirs = self.excluded_dirs[reason]
            skipped.append({"reason": reason + "_directory", "count": len(dirs), "examples": sorted(dirs)[:5]})
        return skipped


def build_index(snapshot, budgets, cache=None, only=None, label=None, keep_text=True):
    index = Index(label or snapshot.label)
    candidates = []
    for rel, size, reason in snapshot.entries():
        if only is not None and rel not in only:
            continue
        if rel.endswith("/"):
            index.excluded_dirs[reason or "excluded"].append(rel)
            continue
        if reason is not None:
            index.records[rel] = {"size": size, "status": "excluded", "reason": reason, "adapter": None}
            index.skipped[reason].append(rel)
            continue
        adapter = adapters.adapter_for(rel)
        if adapter is None:
            index.records[rel] = {"size": size, "status": "no_adapter", "reason": None, "adapter": None}
            continue
        if adapter == "minified":
            index.records[rel] = {"size": size, "status": "excluded", "reason": "minified", "adapter": None}
            index.skipped["minified"].append(rel)
            continue
        if size is not None and size > budgets.max_file_bytes:
            index.records[rel] = {"size": size, "status": "excluded", "reason": "too_large", "adapter": adapter}
            index.skipped["too_large"].append(rel)
            continue
        candidates.append((rel, size, adapter))
    candidates.sort()
    if budgets.max_files and len(candidates) > budgets.max_files:
        for rel, size, adapter in candidates[budgets.max_files:]:
            index.records[rel] = {"size": size, "status": "excluded", "reason": "budget_max_files", "adapter": adapter}
            index.skipped["budget_max_files"].append(rel)
        index.partial_reasons.append("file budget reached: %d of %d analysable files were not parsed (--max-files)"
                                     % (len(candidates) - budgets.max_files, len(candidates)))
        candidates = candidates[:budgets.max_files]
    chunk = 400
    timed_out = False
    total_hit = False
    for start in range(0, len(candidates), chunk):
        batch = candidates[start:start + chunk]
        if timed_out or total_hit:
            for rel, size, adapter in batch:
                reason = "budget_timeout" if timed_out else "budget_total_bytes"
                index.records[rel] = {"size": size, "status": "excluded", "reason": reason, "adapter": adapter}
                index.skipped[reason].append(rel)
            continue
        remaining = budgets.max_total_bytes - index.bytes_read
        contents = snapshot.read_many([c[0] for c in batch], budgets.max_file_bytes, max(0, remaining))
        for rel, size, adapter in batch:
            if budgets.expired():
                timed_out = True
            if timed_out:
                index.records[rel] = {"size": size, "status": "excluded", "reason": "budget_timeout", "adapter": adapter}
                index.skipped["budget_timeout"].append(rel)
                continue
            data, reason = contents.get(rel, (None, "missing"))
            if data is None:
                if reason in ("budget_total_bytes", "too_large_or_budget") and index.bytes_read >= budgets.max_total_bytes * 0.99:
                    reason = "budget_total_bytes"
                    total_hit = True
                index.records[rel] = {"size": size, "status": "excluded", "reason": reason or "unreadable", "adapter": adapter}
                index.skipped[reason or "unreadable"].append(rel)
                continue
            index.bytes_read += len(data)
            index.files_read += 1
            if index.bytes_read > budgets.max_total_bytes:
                total_hit = True
            digest = sha256_bytes(data)
            rec = {"size": len(data), "sha256": digest, "adapter": adapter, "status": "parsed", "reason": None}
            if looks_binary(data):
                rec.update(status="excluded", reason="binary")
                index.records[rel] = rec
                index.skipped["binary"].append(rel)
                continue
            text = decode_text(data)
            gen = adapters.generated_reason(text, adapter)
            if gen:
                rec.update(status="excluded", reason=gen)
                index.records[rel] = rec
                index.skipped[gen].append(rel)
                continue
            facts = None
            version = adapters.version_for(adapter)
            if cache is not None:
                facts = cache.get(rel, digest, version)
                if facts is not None:
                    index.cache_stats["hits"] += 1
                else:
                    index.cache_stats["misses"] += 1
            if facts is None:
                facts = adapters.extract(adapter, rel, text)
                if cache is not None and cache.put(rel, digest, version, facts):
                    index.cache_stats["written"] += 1
            parse = facts.get("parse") or {}
            if not parse.get("ok", True):
                index.parse_errors.append({"path": rel, "mode": parse.get("mode"), "error": parse.get("error")})
            index.records[rel] = rec
            index.facts[rel] = facts
            if keep_text:
                index.texts[rel] = text
    if timed_out:
        index.partial_reasons.append("time budget reached while parsing (--timeout); remaining files were not parsed")
    if total_hit:
        index.partial_reasons.append("total byte budget reached (--max-total-bytes); remaining files were not parsed")
    if cache is not None:
        index.cache_stats["discarded"] = cache.discarded
    return index


def index_single(rel, data, cache=None):
    """Facts for one file's content (used for old versions of changed files)."""
    adapter = adapters.adapter_for(rel)
    if adapter is None or adapter == "minified" or data is None or looks_binary(data):
        return None, None
    text = decode_text(data)
    if adapters.generated_reason(text, adapter):
        return None, text
    version = adapters.version_for(adapter)
    digest = sha256_bytes(data)
    facts = cache.get(rel, digest, version) if cache is not None else None
    if facts is None:
        facts = adapters.extract(adapter, rel, text)
        if cache is not None:
            cache.put(rel, digest, version, facts)
    return facts, text
