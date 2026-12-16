"""Standalone installation (skill folder copied alone to a path with spaces and non-ASCII characters)
and the opt-in fact cache (hits, stale entries, corruption)."""

import glob
import json
import os
import shutil
import unittest

from tests.helpers import SKILL_DIR, analyze, copy_fixture, git_init, impacted, new_dir, run_cli, schema_errors, write_files


class StandaloneTests(unittest.TestCase):
    def test_copied_skill_runs_isolated(self):
        target = os.path.join(new_dir("install"), "skills dir éàü", "blast-radius")
        shutil.copytree(SKILL_DIR, target, ignore=shutil.ignore_patterns("__pycache__"))
        script = os.path.join(target, "scripts", "blast_radius.py")
        code, out, err = run_cli(["capabilities"], script=script)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["tool"]["name"], "blast-radius")
        repo = copy_fixture("polyglot")
        git_init(repo)
        with open(os.path.join(repo, "services", "core", "users.py"), encoding="utf-8") as fh:
            users = fh.read()
        write_files(repo, {"services/core/users.py": users.replace("def get_user(uid):", "def get_user(uid, include_deleted=False):")})
        code, out, err = run_cli(["analyze", "--repo", repo, "--worktree", "--format", "json", "--deterministic"],
                                 script=script, cwd=new_dir("elsewhere"))
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(schema_errors(report), [])
        self.assertIn("services/api/app.py", impacted(report, "direct"))
        for forbidden in ("tests", "fixtures", "evals"):
            self.assertFalse(os.path.exists(os.path.join(target, forbidden)))


class CacheTests(unittest.TestCase):
    def test_cache_hits_stale_and_corrupt_entries(self):
        repo = copy_fixture("polyglot")
        cache = new_dir("cache")
        args = ["analyze", "--repo", repo, "--files", "services/core/users.py", "--cache-dir", cache]
        _c, first = analyze(args)
        c1 = first["coverage"]["cache"]
        self.assertEqual(c1["hits"], 0)
        self.assertGreater(c1["misses"], 0)
        _c, second = analyze(args)
        c2 = second["coverage"]["cache"]
        self.assertEqual(c2["misses"], 0)
        self.assertEqual(c2["hits"], c1["misses"])
        self.assertEqual(impacted(first), impacted(second))
        write_files(repo, {"worker/report.py": "from services.core.users import create_user\n\n\ndef nightly_report():\n"
                                               "    return create_user('a', 'b')\n"})
        _c, third = analyze(args)
        self.assertEqual(third["coverage"]["cache"]["misses"], 1)
        self.assertIn("worker/report.py", impacted(third, "direct"))
        entries = sorted(glob.glob(os.path.join(cache, "facts", "*", "*.json")))
        self.assertTrue(entries)
        for path in entries[:3]:
            with open(path, "w") as fh:
                fh.write("{not json")
        _c, fourth = analyze(args)
        c4 = fourth["coverage"]["cache"]
        self.assertEqual(c4["discarded"], 3)
        self.assertTrue(any("discarded" in w for w in c4["warnings"]))
        self.assertEqual(impacted(fourth), impacted(third))
        self.assertEqual(schema_errors(fourth), [])


if __name__ == "__main__":
    unittest.main()
