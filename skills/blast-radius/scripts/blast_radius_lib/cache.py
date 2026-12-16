"""Opt-in fact cache (``--cache-dir``).

Entries are JSON files keyed by sha256 over (path, content sha256, adapter version), so a
changed file or adapter can never be served stale. Every entry repeats its key and the
cache version; anything that fails validation is discarded with a warning and recomputed.
No pickle, no code: cache files are inert data.
"""

from __future__ import annotations

import json
import os

from . import __version__
from .util import atomic_write_text, sha256_text

CACHE_VERSION = "1"


class Cache:
    def __init__(self, directory):
        self.dir = os.path.abspath(directory)
        self.warnings = []
        self.discarded = 0
        self.pending = {}
        os.makedirs(os.path.join(self.dir, "facts"), exist_ok=True)
        meta_path = os.path.join(self.dir, "cache-meta.json")
        meta = None
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
            except (OSError, ValueError):
                meta = None
            if not isinstance(meta, dict) or meta.get("cache_version") != CACHE_VERSION:
                self.warnings.append("cache metadata missing, corrupt or from another cache version; existing entries "
                                     "will be validated individually")
        try:
            atomic_write_text(meta_path, json.dumps({"cache_version": CACHE_VERSION, "tool_version": __version__,
                                                     "kind": "blast-radius.fact-cache"}, indent=2) + "\n", overwrite=True)
        except OSError as exc:
            self.warnings.append("cache metadata not writable: %s" % exc)

    def _key(self, rel, digest, version):
        return sha256_text("\x00".join((CACHE_VERSION, rel, digest, version)))

    def _path(self, key):
        return os.path.join(self.dir, "facts", key[:2], key + ".json")

    def get(self, rel, digest, version):
        key = self._key(rel, digest, version)
        path = self._path(key)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as fh:
                entry = json.load(fh)
            if not isinstance(entry, dict) or entry.get("key") != key or entry.get("cache_version") != CACHE_VERSION \
                    or entry.get("path") != rel or entry.get("sha256") != digest or entry.get("adapter") != version \
                    or not isinstance(entry.get("facts"), dict):
                raise ValueError("cache entry failed validation")
            return entry["facts"]
        except (OSError, ValueError, RecursionError):
            self.discarded += 1
            if len(self.warnings) < 20:
                self.warnings.append("discarded a corrupt or mismatched cache entry for %s" % rel)
            try:
                os.unlink(path)
            except OSError:
                pass
            return None

    def put(self, rel, digest, version, facts):
        key = self._key(rel, digest, version)
        self.pending[key] = {"key": key, "cache_version": CACHE_VERSION, "path": rel, "sha256": digest,
                             "adapter": version, "facts": facts}
        if len(self.pending) >= 500:
            self.flush()
        return True

    def flush(self):
        for key, entry in sorted(self.pending.items()):
            path = self._path(key)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                atomic_write_text(path, json.dumps(entry, separators=(",", ":")), overwrite=True)
            except (OSError, TypeError, ValueError):
                pass
        self.pending.clear()

    def report(self, stats):
        return {"cache_version": CACHE_VERSION, "tool_version": __version__, "hits": stats.get("hits", 0),
                "misses": stats.get("misses", 0), "written": stats.get("written", 0),
                "discarded": stats.get("discarded", 0), "warnings": self.warnings[:20]}
