"""Fail if shipped skill code imports anything outside the Python standard library (3.10+), and
check that every file parses with the Python 3.10 grammar.

Usage: python tools/check_stdlib_only.py
"""

import ast
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, "skills", "blast-radius", "scripts")
LOCAL = {"blast_radius_lib"}
OPTIONAL = {"tomllib": "guarded by try/except with a fallback for Python 3.10", "_winapi": "tests only"}


def main():
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    if not stdlib:
        print("this check needs Python 3.10+")
        return 2
    problems = []
    for base, _dirs, files in os.walk(SCRIPTS):
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            path = os.path.join(base, f)
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            try:
                tree = ast.parse(source, filename=path, feature_version=(3, 10))
            except SyntaxError as exc:
                problems.append("%s: does not parse as Python 3.10: %s" % (f, exc))
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        continue
                    names = [node.module or ""]
                else:
                    continue
                for n in names:
                    top = n.split(".")[0]
                    if top in LOCAL or top in OPTIONAL:
                        continue
                    if top not in stdlib:
                        problems.append("%s:%d non-stdlib import %s" % (f, node.lineno, n))
    for p in problems:
        print("FAIL " + p)
    print("check_stdlib_only: %d problem(s)" % len(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
