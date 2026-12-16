"""Mutation evaluation: introduce controlled defects into a copy of the polyglot fixture and check
that BlastRadius' results change the way they should. Executed by tests/test_evals.py.

Usage: python evals/mutation/run_mutation.py [--json]
Exit 0 when every mutation is detected, 1 otherwise.
"""

import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO_ROOT, "skills", "blast-radius", "scripts"))

from blast_radius_lib import cli  # noqa: E402
import contextlib  # noqa: E402
import io  # noqa: E402


def run(repo, *extra):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(["analyze", "--repo", repo, "--format", "json", "--deterministic"] + list(extra))
    return code, json.loads(out.getvalue())


def files(report, cls=None):
    return {f["path"] for f in report["impact"]["files"] if cls is None or f["class"] == cls}


def fresh(tmp, name):
    dst = os.path.join(tmp, name)
    shutil.copytree(os.path.join(REPO_ROOT, "fixtures", "polyglot"), dst)
    return dst


def rewrite(repo, rel, old, new):
    path = os.path.join(repo, *rel.split("/"))
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if old not in text:
        raise SystemExit("mutation precondition failed for %s" % rel)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new))


def main():
    tmp = tempfile.mkdtemp(prefix="br-mutation-")
    results = []
    try:
        target = ["--symbol", "services/core/users.py::create_user"]
        _c, base = run(fresh(tmp, "baseline"), *target)

        repo = fresh(tmp, "remove_import_edge")
        rewrite(repo, "services/api/app.py", "from services.core import create_user\n", "")
        rewrite(repo, "services/api/app.py", "user = create_user(body[\"name\"], body[\"email\"])", "user = None")
        _c, r = run(repo, *target)
        results.append({"mutation": "remove import edge app.py -> create_user",
                        "detected": "services/api/app.py" in files(base) and "services/api/app.py" not in files(r)})

        repo = fresh(tmp, "add_cycle")
        rewrite(repo, "services/core/models.py", "from sqlalchemy import Column, Integer, String\n",
                "from sqlalchemy import Column, Integer, String\nfrom services.api import app as _cycle\n")
        code, r = run(repo, *target)
        results.append({"mutation": "add import cycle models.py -> api package",
                        "detected": code == 0 and r["status"]["state"] == "complete" and files(base) <= files(r)})

        repo = fresh(tmp, "remove_route")
        rewrite(repo, "services/api/app.py", "@app.route(\"/api/users\", methods=[\"POST\"])\n", "")
        _c, r = run(repo, *target)
        results.append({"mutation": "remove POST route decorator",
                        "detected": "web/src/api/client.ts" in files(base, "potential_runtime")
                        and "web/src/api/client.ts" not in files(r)})

        repo = fresh(tmp, "remove_test_link")
        rewrite(repo, "tests/test_users.py", "from services.core.users import create_user, normalize_email\n",
                "from services.core.users import normalize_email\n")
        rewrite(repo, "tests/test_users.py", "    user = create_user(\"Ada\", \" ADA@EXAMPLE.COM \")\n    assert user.email == \"ada@example.com\"\n",
                "    assert True\n")
        _c, r = run(repo, *target)
        base_tests = {a["name"] for a in base["tests"]["associated"]}
        new_tests = {a["name"] for a in r["tests"]["associated"]}
        results.append({"mutation": "remove the only test that calls create_user",
                        "detected": "test_create_user_normalizes_email" in base_tests
                        and "test_create_user_normalizes_email" not in new_tests})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ok = all(r["detected"] for r in results)
    if "--json" in sys.argv:
        print(json.dumps({"mutations": results, "all_detected": ok}, indent=2))
    else:
        for r in results:
            print("%-50s %s" % (r["mutation"], "detected" if r["detected"] else "MISSED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
