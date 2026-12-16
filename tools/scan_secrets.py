"""Scan the repository for secret-like literals. Fixtures must build such strings at runtime.

Usage: python tools/scan_secrets.py
"""

import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("slack_token", re.compile(r"\bxox[abprso]-[A-Za-z0-9-]{10,}")),
    ("stripe_live", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{30,}")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
]
SKIP_DIRS = {".git", "__pycache__", "dist", "build", ".venv"}


def main():
    hits = []
    scanned = 0
    for base, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            path = os.path.join(base, f)
            try:
                if os.path.getsize(path) > 2 << 20:
                    continue
                with open(path, "rb") as fh:
                    text = fh.read().decode("utf-8", "replace")
            except OSError:
                continue
            scanned += 1
            for lineno, line in enumerate(text.splitlines(), 1):
                for name, pattern in PATTERNS:
                    if pattern.search(line):
                        hits.append("%s:%d %s" % (os.path.relpath(path, REPO), lineno, name))
    for h in hits:
        print("SECRET-LIKE " + h)
    print("scan_secrets: %d files, %d finding(s)" % (scanned, len(hits)))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
