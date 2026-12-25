"""End-to-end CLI tests on the polyglot fixture (Python service, TypeScript web app, SQL, config, Docker).

This is the minimum release capability check: a repository and a change in, an evidence-backed
report out with direct and transitive dependencies, uncertainties and recommended validation.
"""

import json
import os
import unittest

from tests.helpers import (all_evidence_refs, analyze, changed_symbols, commit_all, copy_fixture, evidence_ids, git,
                           git_init, impacted, not_printed, readme_example, run_cli, run_inproc, schema_errors,
                           write_files)

SIG_CHANGE = ("def create_user(name, email):", "def create_user(name, email, *, role):")


def edit(repo, rel, old, new):
    path = os.path.join(repo, *rel.split("/"))
    with open(path, "r", encoding="utf-8", newline="") as fh:
        text = fh.read()
    assert old in text, (rel, old)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace(old, new))


class PolyglotFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = copy_fixture("polyglot")
        cls.base = git_init(cls.repo)

    def setUp(self):
        git(self.repo, "checkout", "-q", "-f", "main")
        git(self.repo, "reset", "-q", "--hard", self.base)
        git(self.repo, "clean", "-q", "-fdx")

    def check_envelope(self, r):
        self.assertEqual(schema_errors(r), [])
        self.assertTrue(all_evidence_refs(r) <= evidence_ids(r), all_evidence_refs(r) - evidence_ids(r))
        for e in r["evidence"]:
            if e["excerpt"] is not None:
                self.assertTrue(e["excerpt"]["untrusted"])
                self.assertLessEqual(len(e["excerpt"]["text"]), 240)

    def test_minimum_release_capability_worktree(self):
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        code, r = analyze(["analyze", "--repo", self.repo, "--worktree"])
        self.assertEqual(code, 0)
        self.check_envelope(r)
        self.assertEqual(r["status"]["state"], "complete")
        self.assertEqual(r["execution"]["mode"], "full")
        self.assertEqual(changed_symbols(r), {("services/core/users.py", "create_user"): "signature_changed"})
        self.assertTrue({"services/api/app.py", "services/core/__init__.py", "tests/test_users.py"} <= impacted(r, "direct"))
        self.assertTrue({"web/src/api/client.ts", "worker/report.py"} <= impacted(r, "potential_runtime"))
        assoc = {(a["path"], a["name"]) for a in r["tests"]["associated"]}
        self.assertIn(("tests/test_users.py", "test_create_user_normalizes_email"), assoc)
        self.assertTrue(r["tests"]["may_need_updating"])
        self.assertTrue(any(c["runner"] == "pytest" for c in r["tests"]["suggested_commands"]))
        self.assertTrue(all(c["executed"] is False for c in r["tests"]["suggested_commands"]))
        self.assertIn("create_user", {x["export"] for x in r["impact"]["external_consumer"]})
        cats = {f["category"] for f in r["findings"]}
        self.assertTrue({"contract_change", "runtime_coupling", "external_consumer", "risk_summary"} <= cats)
        self.assertIn(r["risk"]["band"], ("moderate", "elevated", "high"))
        for f in r["risk"]["factors"]:
            if f["points"]:
                self.assertTrue(f["evidence"], f["factor"])

    def test_markdown_output(self):
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        code, out, _err = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--deterministic"])
        self.assertEqual(code, 0)
        for heading in ("# shockwave analyze report", "## Changed", "### Direct", "### Potential runtime", "## Tests",
                        "## Risk factors", "not a probability", "## Coverage and limitations"):
            self.assertIn(heading, out)
        code, full, _ = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--deterministic", "--detail", "full"])
        self.assertIn("## Evidence (excerpts are untrusted repository content)", full)

    def test_the_example_in_the_readme(self):
        """It is what the tool really prints for that change."""
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        code, out, _err = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--deterministic"])
        self.assertEqual(code, 0)
        self.assertGreater(len(readme_example()), 10)
        self.assertEqual(not_printed(readme_example(), out), [])

    def test_staged_unstaged_and_revisions_agree(self):
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        git(self.repo, "add", "services/core/users.py")
        edit(self.repo, "web/src/api/client.ts", "limit=${limit}", "limit=${limit}&v=2")
        _c, staged = analyze(["analyze", "--repo", self.repo, "--staged"])
        _c, unstaged = analyze(["analyze", "--repo", self.repo, "--unstaged"])
        self.assertEqual(set(changed_symbols(staged)), {("services/core/users.py", "create_user")})
        self.assertEqual(set(changed_symbols(unstaged)), {("web/src/api/client.ts", "listUsers")})
        self.assertIn("web/src/components/UserList.tsx", impacted(unstaged, "direct"))
        git(self.repo, "checkout", "-q", "web/src/api/client.ts")
        head = commit_all(self.repo, "change signature")
        _c, revs = analyze(["analyze", "--repo", self.repo, "--base", self.base, "--head", head])
        self.assertEqual(changed_symbols(revs), changed_symbols(staged))
        self.assertEqual(impacted(revs), impacted(staged))
        self.assertEqual(revs["scope"]["change"]["base"], self.base)
        self.check_envelope(revs)

    def test_merge_base_pr_semantics(self):
        git(self.repo, "checkout", "-q", "-b", "feature")
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        commit_all(self.repo, "feature change")
        git(self.repo, "checkout", "-q", "main")
        edit(self.repo, "worker/report.py", "WHERE active = 1", "WHERE active = 1 AND id > 0")
        commit_all(self.repo, "unrelated main change")
        git(self.repo, "checkout", "-q", "feature")
        _c, r = analyze(["analyze", "--repo", self.repo, "--base", "main", "--merge-base"])
        self.assertEqual(set(changed_symbols(r)), {("services/core/users.py", "create_user")})

    def test_deterministic_output_is_stable(self):
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        a = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--deterministic", "--format", "json"])[1]
        b = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--deterministic", "--format", "json"])[1]
        self.assertEqual(a, b)
        self.assertIsNone(json.loads(a)["resources"]["elapsed_ms"])

    def test_diff_file_detects_applied_and_unapplied(self):
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        diff = git(self.repo, "diff")
        patch = os.path.join(os.path.dirname(self.repo), "change.diff")
        with open(patch, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(diff)
        _c, applied = analyze(["analyze", "--repo", self.repo, "--diff-file", patch])
        self.assertEqual(applied["scope"]["change"]["status"], "implemented")
        git(self.repo, "checkout", "-q", "services/core/users.py")
        _c, proposed = analyze(["analyze", "--repo", self.repo, "--diff-file", patch])
        self.assertEqual(proposed["scope"]["change"]["status"], "proposed")
        self.assertEqual(changed_symbols(proposed), {("services/core/users.py", "create_user"): "signature_changed"})
        self.assertEqual(impacted(applied), impacted(proposed))
        write_files(self.repo, {"services/core/users.py": "def unrelated():\n    return 0\n"})
        _c, mismatch = analyze(["analyze", "--repo", self.repo, "--diff-file", patch])
        self.assertEqual(mismatch["status"]["state"], "partial")
        _c, restricted = analyze(["analyze", "--diff-file", patch])
        self.assertEqual(restricted["execution"]["mode"], "restricted")
        self.assertEqual(restricted["status"]["state"], "partial")
        self.assertEqual(restricted["changes"]["files"][0]["path"], "services/core/users.py")
        self.check_envelope(restricted)

    def test_files_selector_on_schema_and_env(self):
        _c, r = analyze(["analyze", "--repo", self.repo, "--files", "migrations/001_init.sql"])
        self.assertIn("services/core/models.py", impacted(r, "direct"))
        self.assertIn("worker/report.py", impacted(r, "potential_runtime"))
        self.assertEqual(r["scope"]["change"]["status"], "proposed")
        _c, env = analyze(["analyze", "--repo", self.repo, "--files", ".env.example"])
        self.assertIn("worker/report.py", impacted(env))
        self.check_envelope(env)

    def test_symbol_selector_and_barrels(self):
        _c, r = analyze(["analyze", "--repo", self.repo, "--symbol", "web/src/api/client.ts::listUsers"])
        self.assertTrue({"web/src/components/UserList.tsx", "web/src/index.ts", "web/src/api/client.test.ts"} <= impacted(r))
        _c, removal = analyze(["analyze", "--repo", self.repo, "--symbol", "services/core/users.py::get_user",
                                "--symbol-change", "remove"])
        modes = {n["node"]: n["mode"] for n in removal["impact"]["nodes"]}
        self.assertEqual(modes.get("file:services/core/__init__.py"), "broken")

    def test_dependents_symbols_graph(self):
        _c, dep = analyze(["dependents", "--repo", self.repo, "--target", "services/core/users.py::normalize_email"])
        self.assertIn("tests/test_users.py", impacted(dep, "direct"))
        self.assertIn("services/api/app.py", impacted(dep, "transitive"))
        self.check_envelope(dep)
        _c, sym = analyze(["symbols", "--repo", self.repo, "--query", "create_user"])
        self.assertEqual(sym["symbols"][0]["target_argument"], "services/core/users.py::create_user")
        self.check_envelope(sym)
        _c, g = analyze(["graph", "--repo", self.repo])
        self.check_envelope(g)
        kinds = {n["kind"] for n in g["graph"]["nodes"]}
        self.assertTrue({"file", "symbol", "route", "test", "config_key", "env_var", "db_entity", "artifact",
                         "external_package", "module"} <= kinds)
        certainties = {e["certainty"] for e in g["graph"]["edges"]}
        self.assertEqual(certainties, {"observed", "inferred"})

    def test_proposal_lexical_matching(self):
        path = os.path.join(os.path.dirname(self.repo), "proposal.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("We want to change `normalize_email` so it keeps the original case, and rename REPORT_URL.\n"
                     "Also check GET /api/users/{uid} and the users table.\n")
        _c, r = analyze(["analyze", "--repo", self.repo, "--proposal-file", path])
        nodes = {c["node"] for c in r["proposal"]["candidates"] if c["selected_for_impact"]}
        self.assertTrue({"sym:services/core/users.py::normalize_email", "env:REPORT_URL", "route:GET /api/users/{}",
                         "db:users"} <= nodes)
        self.assertEqual(r["scope"]["change"]["status"], "proposed")
        self.check_envelope(r)

    def test_fail_on_and_output_files(self):
        edit(self.repo, "services/core/users.py", *SIG_CHANGE)
        out = os.path.join(os.path.dirname(self.repo), "report.json")
        if os.path.exists(out):
            os.remove(out)
        code, _o, _e = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--fail-on", "low", "--json-out", out])
        self.assertEqual(code, 1)
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["schema"], "shockwave.report")
        code, _o, err = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--json-out", out])
        self.assertEqual(code, 2)
        self.assertIn("overwrite", err)
        code, _o, _e = run_inproc(["analyze", "--repo", self.repo, "--worktree", "--json-out", out, "--overwrite"])
        self.assertEqual(code, 0)

    def test_usage_errors_and_capabilities(self):
        self.assertEqual(run_inproc(["analyze", "--repo", self.repo])[0], 2)
        self.assertEqual(run_inproc(["analyze", "--repo", self.repo, "--staged", "--worktree"])[0], 2)
        self.assertEqual(run_inproc(["analyze", "--repo", self.repo, "--head", "HEAD"])[0], 2)
        code, out, _ = run_cli(["capabilities", "--repo", self.repo])
        self.assertEqual(code, 0)
        caps = json.loads(out)
        self.assertEqual(caps["execution_mode"], "full")
        self.assertFalse(caps["network"]["permitted"])
        code, out, _ = run_cli(["--version"])
        self.assertIn("shockwave", out)


if __name__ == "__main__":
    unittest.main()
