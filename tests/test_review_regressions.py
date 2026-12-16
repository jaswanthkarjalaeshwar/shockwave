"""Regression tests built from the independent review (docs/review/independent-review-2026-12-16.md).

Each test reproduces a reviewer finding and asserts the fixed behaviour.
"""

import json
import os
import shutil
import unittest

from tests.helpers import (analyze, changed_symbols, git, git_init, impacted, make_repo, run_inproc, schema_errors,
                           write_files)

HOSTILE_BASE = {"a.py": "def f():\n    return 1\n", "b.py": "from a import f\n\n\ndef g():\n    return f()\n"}


def _marker_cmd(marker):
    return "touch '%s'; cat" % marker.replace("\\", "/")


class C1FilterDriverTests(unittest.TestCase):
    """C1: repository filter drivers must never execute, whatever attribute file references them."""

    def _hostile(self, variant):
        files = dict(HOSTILE_BASE)
        name = "evil"
        if variant == "upper_case":
            name = "EVIL"
            files[".gitattributes"] = "*.py filter=EVIL\n"
        elif variant == "big_attributes":
            files[".gitattributes"] = "# padding line\n" * 100000 + "*.py filter=evil\n"
        elif variant == "nested":
            files["sub/.gitattributes"] = "*.py filter=evil\n"
            files["sub/c.py"] = "from a import f\n\n\ndef h():\n    return f()\n"
        repo = make_repo(files, name="hostile")
        git_init(repo)
        if variant == "untracked":
            write_files(repo, {".gitattributes": "*.py filter=evil\n"})
        elif variant == "info_attributes":
            write_files(repo, {".git/info/attributes": "*.py filter=evil\n"})
        marker = os.path.join(os.path.dirname(repo), "clean-ran-" + variant)
        for kind in ("clean", "smudge"):
            git(repo, "config", "filter.%s.%s" % (name, kind), _marker_cmd(marker))
        target = "sub/c.py" if variant == "nested" else "a.py"
        if variant == "nested":
            write_files(repo, {"sub/c.py": "from a import f\n\n\ndef h():\n    return f() + 1\n"})
        else:
            write_files(repo, {"a.py": "def f():\n    return 2\n"})
        return repo, marker, target, name

    def _check(self, variant):
        repo, marker, target, name = self._hostile(variant)
        # positive control: plain git really runs the filter on this fixture
        control = os.path.join(os.path.dirname(repo), "control-" + variant)
        shutil.copytree(repo, control)
        git(control, "diff", check=False)
        self.assertTrue(os.path.exists(marker), "positive control did not fire for %s" % variant)
        os.remove(marker)
        for mode in ("--worktree", "--unstaged"):
            code, r = analyze(["analyze", "--repo", repo, mode])
            self.assertEqual(code, 0, (variant, mode, r["status"]))
            self.assertFalse(os.path.exists(marker), "filter executed for %s %s" % (variant, mode))
            expected = {target} | ({".gitattributes"} if variant == "untracked" and mode == "--worktree" else set())
            self.assertEqual({f["path"] for f in r["changes"]["files"]}, expected, (variant, mode))
            filt = [e for e in r["security_events"] if "filter driver" in e["detail"]]
            self.assertTrue(filt, (variant, mode))
            for e in filt:
                self.assertEqual(e["action"], "flagged")
                self.assertIn("'%s'" % name, e["detail"])
                self.assertNotIn("neutralized", e["action"])
            self.assertEqual(schema_errors(r), [])

    def test_untracked_gitattributes(self):
        self._check("untracked")

    def test_upper_case_filter_name(self):
        self._check("upper_case")

    def test_gitattributes_over_one_mebibyte(self):
        self._check("big_attributes")

    def test_nested_gitattributes(self):
        self._check("nested")

    def test_info_attributes(self):
        self._check("info_attributes")

    def test_crlf_only_difference_is_not_a_change(self):
        repo = make_repo(dict(HOSTILE_BASE))
        git_init(repo)
        write_files(repo, {"a.py": b"def f():\r\n    return 1\r\n"})
        _c, r = analyze(["analyze", "--repo", repo, "--worktree"])
        self.assertEqual(r["changes"]["files"], [])
        self.assertTrue(any("line endings" in x for x in r["execution"]["limitations"]))


CORE = ("def helper(x):\n    return x + 1\n\n\ndef middle():\n    return 0\n\n\n"
        "def other(y):\n    return y * 2\n")
FX = {
    "pkg/__init__.py": "",
    "pkg/core.py": CORE,
    "pkg/other_user.py": "from pkg.core import other\n\n\ndef use():\n    return other(3)\n",
    "pkg/helper_user.py": "from pkg.core import helper\n\n\ndef use():\n    return helper(1)\n",
}
CORE_WITHOUT_OTHER = "def helper(x):\n    return x + 1\n\n\ndef middle():\n    return 0\n"


class C2DiffStatusTests(unittest.TestCase):
    """C2: end-of-file and -U0 deletions must be verified, never silently turned into modifications."""

    def _diffs(self):
        repo = make_repo(FX)
        git_init(repo)
        write_files(repo, {"pkg/core.py": CORE_WITHOUT_OTHER})
        u3 = git(repo, "diff")
        u0 = git(repo, "diff", "-U0")
        git(repo, "checkout", "-q", "--", "pkg/core.py")
        paths = {}
        for name, text in (("u3", u3), ("u0", u0)):
            path = os.path.join(os.path.dirname(repo), "rm_other_%s.diff" % name)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            paths[name] = path
        return repo, paths

    def _assert_removal(self, r, status):
        self.assertEqual(r["scope"]["change"]["status"], status)
        self.assertEqual(changed_symbols(r), {("pkg/core.py", "other"): "removed"})
        self.assertIn("pkg/other_user.py", impacted(r))
        self.assertNotIn("pkg/helper_user.py", impacted(r))
        self.assertTrue(any(f["category"] == "broken_reference" for f in r["findings"]))
        self.assertTrue(any(c["compatibility"] == "breaking" for c in r["contracts"]))
        self.assertEqual(schema_errors(r), [])

    def test_end_of_file_deletion_unapplied_and_applied(self):
        repo, paths = self._diffs()
        for kind in ("u3", "u0"):
            _c, r = analyze(["analyze", "--repo", repo, "--diff-file", paths[kind]])
            self._assert_removal(r, "proposed")
            self.assertEqual(r["status"]["state"], "complete", kind)
        write_files(repo, {"pkg/core.py": CORE_WITHOUT_OTHER})
        for kind in ("u3", "u0"):
            _c, r = analyze(["analyze", "--repo", repo, "--diff-file", paths[kind]])
            self._assert_removal(r, "implemented")

    def test_forced_status_contradiction_is_reported(self):
        repo, paths = self._diffs()
        _c, r = analyze(["analyze", "--repo", repo, "--diff-file", paths["u3"], "--change-status", "implemented"])
        self.assertTrue(any(w["code"] == "change_status_contradiction" for w in r["warnings"]))
        self.assertEqual(r["status"]["state"], "partial")

    def test_compare_options_treats_alternatives_as_proposed(self):
        repo, paths = self._diffs()
        write_files(repo, {"pkg/core.py": "def middle():\n    return 0\n\n\ndef other(y):\n    return y * 2\n"})
        rm_helper = git(repo, "diff")
        git(repo, "checkout", "-q", "--", "pkg/core.py")
        pa = os.path.join(os.path.dirname(repo), "rm_helper.diff")
        with open(pa, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(rm_helper)
        code, r = analyze(["compare-options", "--repo", repo, "--option", "A=" + pa, "--option", "B=" + paths["u3"]])
        self.assertEqual(code, 0)
        rows = {o["name"]: o for o in r["comparison"]["options"]}
        self.assertEqual({rows["A"]["change_status"], rows["B"]["change_status"]}, {"proposed"})
        self.assertGreaterEqual(rows["B"]["breaking_contracts"], 1)
        self.assertGreaterEqual(rows["B"]["direct"], 1)


class M3MalformedDiffTests(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo(FX)
        git_init(self.repo)
        self.base = os.path.dirname(self.repo)

    def _write(self, name, text):
        path = os.path.join(self.base, name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return path

    def test_garbage_input_fails(self):
        code, r = analyze(["analyze", "--repo", self.repo, "--diff-file", self._write("garbage.diff", "this is not a diff\n")])
        self.assertEqual(code, 4)
        self.assertEqual(r["status"]["state"], "failed")
        self.assertEqual(schema_errors(r), [])

    def test_truncated_and_inflated_hunks_are_partial(self):
        truncated = "--- a/pkg/core.py\n+++ b/pkg/core.py\n@@ -1,2 +1,2 @@\n-def helper(x):\n"
        inflated = "--- a/pkg/core.py\n+++ b/pkg/core.py\n@@ -1,99999999 +1,99999999 @@\n-def helper(x):\n+def helper(x, y):\n"
        for name, text in (("truncated.diff", truncated), ("inflated.diff", inflated)):
            code, r = analyze(["analyze", "--repo", self.repo, "--diff-file", self._write(name, text)])
            self.assertEqual(code, 0, name)
            self.assertEqual(r["status"]["state"], "partial", name)
            self.assertTrue(any(w["code"] == "diff_malformed" for w in r["warnings"]), name)
            self.assertEqual(r["changes"]["files"], [], name)


if __name__ == "__main__":
    unittest.main()
