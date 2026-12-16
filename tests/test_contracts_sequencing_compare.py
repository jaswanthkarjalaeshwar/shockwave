"""P1 features: contract drift, advisory sequencing and compare-options."""

import os
import unittest

from tests.helpers import analyze, copy_fixture, git, git_init, make_repo, run_inproc, schema_errors, write_files


def contracts(report, category=None):
    return [(c["category"], c["compatibility"], c["support"], c["description"]) for c in report["contracts"]
            if category is None or c["category"] == category]


def worktree_report(before, after):
    repo = make_repo(before)
    git_init(repo)
    write_files(repo, after)
    code, r = analyze(["analyze", "--repo", repo, "--worktree"])
    assert code in (0, 1), code
    return r


class ContractDriftTests(unittest.TestCase):
    def test_python_signatures(self):
        r = worktree_report(
            {"api.py": "def create(name, email):\n    return 1\n\n\ndef update(uid, data=None):\n    return 2\n",
             "use.py": "from api import create, update\n\n\ndef run():\n    return create('a', 'b') + update(1)\n"},
            {"api.py": "def create(name, email, *, role):\n    return 1\n\n\ndef update(uid, data=None, notify=False):\n    return 2\n"})
        items = contracts(r, "function_signature")
        self.assertIn(("function_signature", "breaking", "supported", "new required keyword-only parameter 'role'"), items)
        self.assertIn(("function_signature", "compatible", "supported", "new optional parameter 'notify'"), items)
        self.assertEqual(schema_errors(r), [])
        self.assertTrue(any(s["strategy"] == "compatibility_first" for s in r["sequencing"]))

    def test_python_models_events_auth_and_routes(self):
        r = worktree_report(
            {"models.py": "from pydantic import BaseModel\n\n\nclass User(BaseModel):\n    id: int\n    email: str\n\n\n"
                          "class UserCreatedEvent(BaseModel):\n    user_id: int\n",
             "views.py": "from flask import Flask\napp = Flask(__name__)\n\n\n@app.route('/admin')\n@login_required\n"
                         "def admin():\n    return 'x'\n\n\n@app.route('/old')\ndef old():\n    return 'o'\n"},
            {"models.py": "from pydantic import BaseModel\n\n\nclass User(BaseModel):\n    id: int\n    phone: str\n\n\n"
                          "class UserCreatedEvent(BaseModel):\n    user_id: int\n    source: str\n",
             "views.py": "from flask import Flask\napp = Flask(__name__)\n\n\n@app.route('/admin')\ndef admin():\n    return 'x'\n"})
        items = contracts(r)
        self.assertIn(("data_shape", "breaking", "supported", "field 'email' removed"), items)
        self.assertIn(("data_shape", "breaking", "supported", "new required field 'phone'"), items)
        self.assertIn(("event_payload", "breaking", "heuristic", "new required field 'source'"), items)
        self.assertTrue(any(c[0] == "auth" and c[1] == "breaking" and "login_required" in c[3] for c in items))
        self.assertTrue(any(c[0] == "route" and c[1] == "breaking" for c in items))
        sec = next(f for f in r["risk"]["factors"] if f["factor"] == "security_sensitive")
        self.assertEqual(sec["points"], 3)

    def test_typescript_fields_exports_and_params(self):
        r = worktree_report(
            {"src/api.ts": "export interface User {\n  id: string;\n  name?: string;\n}\n"
                           "export function load(id: string) {\n  return id;\n}\n"
                           "export function legacy() {\n  return 1;\n}\n",
             "src/use.ts": "import { load, type User } from './api';\nexport function run(u: User) {\n  return load(u.id);\n}\n"},
            {"src/api.ts": "export interface User {\n  id: string;\n  name: string;\n}\n"
                           "export function load(id: string, opts: object) {\n  return id;\n}\n"})
        items = contracts(r)
        self.assertIn(("data_shape", "breaking", "heuristic", "field 'name' became required"), items)
        self.assertTrue(any(c[0] == "export" and c[1] == "breaking" and "legacy" in c[3] for c in items))
        self.assertIn(("function_signature", "potentially_breaking", "heuristic", "required parameters 1 -> 2"), items)

    def test_config_env_schema_and_dependencies(self):
        r = worktree_report(
            {"config/app.json": '{"db": {"host": "x", "pool": 5}}',
             "svc.py": "import os\n\n\ndef conn():\n    return os.environ.get('DB_HOST')\n",
             "migrations/001.sql": "CREATE TABLE users (id INT PRIMARY KEY);\n",
             "package.json": '{"name": "w", "private": true, "dependencies": {"left-pad": "^1.0.0"}}'},
            {"config/app.json": '{"db": {"host": "x", "pool": "5"}}',
             "svc.py": "import os\n\n\ndef conn():\n    return os.environ.get('DB_HOST') + os.environ['DB_PASSWORD_FILE']\n",
             "migrations/002.sql": "ALTER TABLE users ADD COLUMN tenant_id INT NOT NULL, DROP COLUMN legacy;\n",
             "package.json": '{"name": "w", "private": true, "dependencies": {"left-pad": "^2.0.0"}}'})
        items = contracts(r)
        self.assertIn(("config_key", "potentially_breaking", "supported", "configuration key value changed"), items)
        self.assertTrue(any(c[0] == "env_var" and c[1] == "potentially_breaking" for c in items))
        self.assertTrue(any(c[0] == "db_schema" and c[1] == "breaking" and "NOT NULL" in c[3] for c in items))
        self.assertTrue(any(c[0] == "db_schema" and c[1] == "breaking" and "drop column legacy" in c[3] for c in items))
        self.assertIn(("dependency", "potentially_breaking", "supported", "version ^1.0.0 -> ^2.0.0"), items)
        strategies = {s["strategy"] for s in r["sequencing"]}
        self.assertTrue({"expand_contract", "dual_read", "rollback"} <= strategies)
        self.assertTrue(all(s["advisory"] for s in r["sequencing"]))
        self.assertEqual(schema_errors(r), [])


class SequencingTests(unittest.TestCase):
    def test_provider_first_order(self):
        r = worktree_report(
            {"a.py": "def a():\n    return 1\n", "b.py": "from a import a\n\n\ndef b():\n    return a()\n",
             "c.py": "from b import b\n\n\ndef c():\n    return b()\n"},
            {"a.py": "def a():\n    return 2\n", "b.py": "from a import a\n\n\ndef b():\n    return a() + 1\n",
             "c.py": "from b import b\n\n\ndef c():\n    return b() + 1\n"})
        step = next(s for s in r["sequencing"] if s["strategy"] == "provider_first")["steps"][0]
        self.assertLess(step.index("a.py"), step.index("b.py"))
        self.assertLess(step.index("b.py"), step.index("c.py"))


class CompareOptionsTests(unittest.TestCase):
    def test_compare_two_alternatives(self):
        repo = copy_fixture("polyglot")
        git_init(repo)
        users = os.path.join(repo, "services", "core", "users.py")
        with open(users, encoding="utf-8") as fh:
            original = fh.read()
        write_files(repo, {"services/core/users.py": original.replace("def create_user(name, email):",
                                                                     "def create_user(name, email, *, role):")})
        diff_a = git(repo, "diff")
        write_files(repo, {"services/core/users.py": original + "\n\ndef create_user_with_role(name, email, role):\n"
                                                                "    user = create_user(name, email)\n    user.role = role\n"
                                                                "    return user\n"})
        diff_b = git(repo, "diff")
        write_files(repo, {"services/core/users.py": original})
        base = os.path.dirname(repo)
        pa, pb = os.path.join(base, "a.diff"), os.path.join(base, "b.diff")
        for path, text in ((pa, diff_a), (pb, diff_b)):
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        code, r = analyze(["compare-options", "--repo", repo, "--option", "change_signature=" + pa,
                           "--option", "add_wrapper=" + pb])
        self.assertEqual(code, 0)
        self.assertEqual(schema_errors(r), [])
        rows = {o["name"]: o for o in r["comparison"]["options"]}
        self.assertGreater(rows["change_signature"]["breaking_contracts"], rows["add_wrapper"]["breaking_contracts"])
        self.assertGreater(rows["change_signature"]["risk_points"], rows["add_wrapper"]["risk_points"])
        self.assertLess(rows["change_signature"]["diff_lines"], rows["add_wrapper"]["diff_lines"])
        self.assertTrue(any("smaller diff is not lower risk" in o for o in r["comparison"]["observations"]))
        self.assertIn("smaller diff", r["comparison"]["caveat"])
        code, _o, err = run_inproc(["compare-options", "--repo", repo, "--option", "only=" + pa])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
