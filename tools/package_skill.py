"""Build a deterministic zip of skills/<name> (sorted entries, fixed timestamps and permissions,
no __pycache__) and print its sha256. Two builds of the same tree produce identical bytes.

Usage: python tools/package_skill.py [--skill blast-radius] [--out dist/blast-radius.zip]
"""

import argparse
import hashlib
import os
import sys
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXED = (1980, 1, 1, 0, 0, 0)


def build(skill, out):
    src = os.path.join(REPO, "skills", skill)
    entries = []
    for base, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith("."))
        for f in sorted(files):
            if f.endswith((".pyc", ".pyo")) or f.startswith("."):
                continue
            full = os.path.join(base, f)
            if os.path.islink(full):
                raise SystemExit("refusing to package a symlink: %s" % full)
            rel = os.path.relpath(full, os.path.dirname(src)).replace(os.sep, "/")
            entries.append((rel, full))
    entries.sort()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = out + ".tmp"
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel, full in entries:
            info = zipfile.ZipInfo(rel, date_time=FIXED)
            info.external_attr = (0o644 << 16)
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(full, "rb") as fh:
                data = fh.read().replace(b"\r\n", b"\n") if rel.endswith((".py", ".md", ".json", ".txt")) else fh.read()
            zf.writestr(info, data)
    os.replace(tmp, out)
    with open(out, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    return digest, len(entries)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", default="blast-radius")
    ap.add_argument("--out", default=os.path.join(REPO, "dist", "blast-radius.zip"))
    args = ap.parse_args()
    digest, n = build(args.skill, args.out)
    print("%s  %s (%d files)" % (digest, os.path.relpath(args.out, REPO), n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
