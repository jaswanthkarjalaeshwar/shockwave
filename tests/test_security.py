"""Security boundary tests: path containment, symlinks, credential files, broad roots, git option
injection, hidden characters, secret redaction in evidence, hostile input robustness."""

import json
import os
import unittest

from tests.helpers import analyze, git_init, impacted, make_repo, run_inproc, schema_errors, write_files


def fake(*parts):
    return "".join(parts)


class PathBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo({"a.py": "def f():\n    return 1\n"})
        outside = os.path.join(os.path.dirname(self.repo), "outside.py")
        with open(outside, "w") as fh:
            fh.write("def g():\n    return 2\n")

    def test_traversal_in_files_and_symbols_is_blocked(self):
        code, r = analyze(["analyze", "--repo", self.repo, "--files", "../outside.py"])
        self.assertEqual(code, 3)
        self.assertEqual(r["status"]["state"], "blocked")
        self.assertEqual(schema_errors(r), [])
        code, _r = analyze(["analyze", "--repo", self.repo, "--symbol", "../outside.py::g"])
        self.assertEqual(code, 3)
        abs_outside = os.path.join(os.path.dirname(self.repo), "outside.py")
        code, _r = analyze(["analyze", "--repo", self.repo, "--files", abs_outside])
        self.assertEqual(code, 3)

    def test_broad_root_is_refused(self):
        code, r = analyze(["analyze", "--repo", os.path.expanduser("~"), "--files", "x.py"])
        self.assertEqual(code, 3)
        self.assertIn("home directory", r["status"]["reasons"][0])

    def test_git_option_injection_is_rejected(self):
        git_init(self.repo)
        code, _out, _err = run_inproc(["analyze", "--repo", self.repo, "--base", "--output=pwned.txt"])
        self.assertEqual(code, 2)
        code, r = analyze(["analyze", "--repo", self.repo, "--base=--output=pwned.txt"])
        self.assertEqual(code, 3)
        self.assertEqual(r["status"]["state"], "blocked")
        code, r = analyze(["analyze", "--repo", self.repo, "--base", "HEAD", "--head=-p"])
        self.assertEqual(code, 3)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "pwned.txt")))

    def test_diff_file_with_traversal_paths(self):
        patch = os.path.join(os.path.dirname(self.repo), "evil.diff")
        with open(patch, "w") as fh:
            fh.write("--- a/../../outside.py\n+++ b/../../outside.py\n@@ -1 +1 @@\n-x\n+y\n"
                     "--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 3\n")
        code, r = analyze(["analyze", "--repo", self.repo, "--diff-file", patch])
        self.assertEqual(code, 0)
        self.assertTrue(any(s["kind"] == "unsafe_path_rejected" for s in r["security_events"]))
        self.assertEqual([f["path"] for f in r["changes"]["files"]], ["a.py"])


class SensitiveContentTests(unittest.TestCase):
    def test_env_files_and_keys_are_never_read(self):
        secret = fake("sk_", "live_", "Z" * 24)
        repo = make_repo({
            "app.py": "import os\n\n\ndef key():\n    return os.environ['PAYMENT_KEY']\n",
            ".env": "PAYMENT_KEY=" + secret + "\n",
            "deploy/id_rsa": "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n",
            ".env.example": "PAYMENT_KEY=\n",
        })
        _c, r = analyze(["analyze", "--repo", repo, "--files", "app.py"])
        dumped = json.dumps(r)
        self.assertNotIn(secret, dumped)
        reasons = {s["reason"] for s in r["coverage"]["skipped"]}
        self.assertIn("env_file", reasons)
        self.assertIn("credential_file", reasons)

    def test_secret_in_changed_code_is_redacted_in_evidence(self):
        token = fake("ghp_", "A" * 36)
        repo = make_repo({"lib.py": "def f():\n    return 1\n", "use.py": "from lib import f\nTOKEN = '%s'\n\n\ndef g():\n    return f()\n" % token})
        git_init(repo)
        write_files(repo, {"lib.py": "def f():\n    return 2\n"})
        _c, r = analyze(["analyze", "--repo", repo, "--worktree", "--detail", "full"])
        code, md, _ = run_inproc(["analyze", "--repo", repo, "--worktree", "--detail", "full"])
        self.assertNotIn(token, json.dumps(r))
        self.assertNotIn(token, md)

    def test_hidden_bidi_characters_in_changed_lines_are_flagged(self):
        repo = make_repo({"lib.py": "def f(user):\n    return user\n"})
        git_init(repo)
        write_files(repo, {"lib.py": "def f(user):\n    access = 'user‮ ⁦// admin⁩ ⁦'\n    return user\n"})
        _c, r = analyze(["analyze", "--repo", repo, "--worktree"])
        self.assertTrue(any(s["kind"] == "hidden_characters_observed" for s in r["security_events"]))
        dumped = json.dumps(r, ensure_ascii=False)
        self.assertNotIn("‮", dumped)


class SymlinkTests(unittest.TestCase):
    def test_symlink_escape_is_not_followed(self):
        base = make_repo({"inside/a.py": "def f():\n    return 1\n"})
        secret_dir = make_repo({"secret.py": "PASSWORD_HINT = 'do-not-read'\n"})
        link = os.path.join(base, "inside", "linked")
        try:
            os.symlink(secret_dir, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            try:
                import _winapi  # Windows: a junction needs no elevated privileges
                _winapi.CreateJunction(secret_dir, link)
            except (ImportError, OSError, AttributeError):
                self.skipTest("neither symlinks nor junctions can be created on this system")
        code, r = analyze(["graph", "--repo", base])
        self.assertEqual(code, 0)
        self.assertNotIn("do-not-read", json.dumps(r))
        self.assertNotIn("secret.py", json.dumps(r["graph"]))
        self.assertTrue(any(s["reason"] == "symlink" for s in r["coverage"]["skipped"]))


class RobustnessTests(unittest.TestCase):
    def test_hostile_files_do_not_crash_analysis(self):
        repo = make_repo({
            "deep.py": "x = " + "[" * 3000 + "]" * 3000 + "\n",
            "binary.py": b"\x00\x01\x02import os\n",
            "bad.ts": "export const x = `unterminated ${ (((( \n import y from './y'",
            "huge_line.js": "var a = '" + "x" * 300000 + "';\n",
            "weird name (copy).py": "def f():\n    return 1\n",
            "unicode_éè.py": "from deep import x\n",
            "ok.py": "def g():\n    return 1\n",
        })
        code, r = analyze(["analyze", "--repo", repo, "--files", "ok.py"])
        self.assertEqual(code, 0)
        self.assertEqual(schema_errors(r), [])
        code, g = analyze(["graph", "--repo", repo])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
