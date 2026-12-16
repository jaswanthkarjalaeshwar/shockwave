"""Module resolution, name binding and impact-propagation semantics on synthetic repositories."""

import unittest

from tests.helpers import analyze, build_graph, commit_all, edges_between, git_init, impacted, make_repo, schema_errors, write_files


class PythonResolutionTests(unittest.TestCase):
    def test_src_layout_namespace_package_aliases_and_barrels(self):
        g, linker, _i, _r = build_graph({
            "pyproject.toml": "[project]\nname = 'acme'\n",
            "src/acme/__init__.py": "from .core import run as start\n",
            "src/acme/core.py": "def run():\n    return 1\n",
            "src/acme/util/helpers.py": "def helper():\n    return 2\n",
            "app/main.py": "import acme.util.helpers as h\nfrom acme import start\n\n\ndef main():\n    h.helper()\n    return start()\n",
        })
        self.assertTrue(edges_between(g, "sym:app/main.py::main", "sym:src/acme/util/helpers.py::helper", "calls"))
        self.assertTrue(edges_between(g, "sym:app/main.py::main", "sym:src/acme/core.py::run", "calls"))
        self.assertTrue(edges_between(g, "file:app/main.py", "file:src/acme/util/helpers.py", "imports"))
        self.assertEqual(linker.unresolved, [])

    def test_relative_imports_and_unresolved_internal(self):
        g, linker, _i, _r = build_graph({
            "pkg/__init__.py": "",
            "pkg/a.py": "from . import b\nfrom .b import thing\nfrom .missing import nope\n\n\ndef f():\n    return b.thing() + thing()\n",
            "pkg/b.py": "def thing():\n    return 1\n",
        })
        self.assertTrue(edges_between(g, "sym:pkg/a.py::f", "sym:pkg/b.py::thing"))
        self.assertTrue(any(u["spec"].endswith("missing:nope") for u in linker.unresolved))

    def test_dynamic_import_literal_is_inferred_and_nonliteral_is_uncertain(self):
        g, linker, _i, _r = build_graph({
            "plug/__init__.py": "", "plug/alpha.py": "X = 1\n",
            "loader.py": "import importlib\n\n\ndef load(n):\n    importlib.import_module('plug.alpha')\n    return importlib.import_module('plug.' + n)\n",
        })
        e = edges_between(g, "file:loader.py", "file:plug/alpha.py", "imports")
        self.assertTrue(e and e[0]["certainty"] == "inferred")
        self.assertTrue(any(u["kind"] == "dynamic_import" for u in linker.uncertain))


class JsResolutionTests(unittest.TestCase):
    def test_workspaces_tsconfig_extends_paths_and_ts_esm(self):
        g, linker, _i, _r = build_graph({
            "package.json": '{"private": true, "workspaces": ["packages/*", "apps/*"]}',
            "packages/core/package.json": '{"name": "@acme/core", "main": "dist/index.js"}',
            "packages/core/src/index.ts": "export { format } from './format.js';\n",
            "packages/core/src/format.ts": "export function format(x: string) {\n  return x;\n}\n",
            "apps/web/package.json": '{"name": "@acme/web", "private": true}',
            "apps/web/tsconfig.json": '{\n  // base config\n  "extends": "./tsconfig.base.json",\n}\n',
            "apps/web/tsconfig.base.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"~/*": ["src/*"]}}}',
            "apps/web/src/page.tsx": "import { format } from '@acme/core';\nimport { thing } from '~/lib/thing';\n"
                                     "export function Page() {\n  return format(thing);\n}\n",
            "apps/web/src/lib/thing/index.ts": "export const thing = 'x';\n",
        })
        self.assertTrue(edges_between(g, "sym:apps/web/src/page.tsx::Page", "sym:packages/core/src/format.ts::format", "calls"))
        self.assertTrue(edges_between(g, "sym:apps/web/src/page.tsx::Page", "sym:apps/web/src/lib/thing/index.ts::thing"))
        rules = {e["attrs"].get("resolution") for e in g.edges if e["src"] == "file:apps/web/src/page.tsx" and e["kind"] == "imports"}
        self.assertEqual(rules, {"workspace_package", "tsconfig_paths"})
        reexp = edges_between(g, "file:packages/core/src/index.ts", "file:packages/core/src/format.ts", "imports")
        self.assertEqual(reexp[0]["attrs"]["resolution"], "relative")

    def test_pnpm_workspace_and_commonjs(self):
        g, _l, _i, _r = build_graph({
            "pnpm-workspace.yaml": "packages:\n  - 'libs/*'\n",
            "libs/svc/package.json": '{"name": "svc", "main": "index.js"}',
            "libs/svc/index.js": "function run() { return 1 }\nmodule.exports = { run };\n",
            "bin/cli.js": "const svc = require('svc');\nfunction main() { return svc.run(); }\nmodule.exports = main;\n",
        })
        self.assertTrue(edges_between(g, "sym:bin/cli.js::main", "sym:libs/svc/index.js::run", "calls"))


class ImpactSemanticsTests(unittest.TestCase):
    def _repo(self, files):
        repo = make_repo(files)
        git_init(repo)
        return repo

    def test_cycle_terminates_and_classifies(self):
        repo = make_repo({
            "a.py": "from b import h\n\n\ndef f():\n    return 1\n\n\ndef k():\n    return h()\n",
            "b.py": "from c import g\n\n\ndef h():\n    return g()\n",
            "c.py": "from a import f\n\n\ndef g():\n    return f()\n",
        })
        code, r = analyze(["analyze", "--repo", repo, "--symbol", "a.py::f"])
        self.assertEqual(code, 0)
        self.assertEqual(r["status"]["state"], "complete")
        self.assertEqual(impacted(r, "direct"), {"c.py"})
        self.assertEqual(impacted(r, "transitive"), {"b.py"})
        self.assertEqual(schema_errors(r), [])

    def test_named_import_precision(self):
        repo = make_repo({
            "m.py": "def f1():\n    return 1\n\n\ndef f2():\n    return 2\n",
            "x.py": "from m import f1\n\n\ndef use():\n    return f1()\n",
            "y.py": "from m import f2\n\n\ndef use():\n    return f2()\n",
        })
        _c, r = analyze(["analyze", "--repo", repo, "--symbol", "m.py::f1"])
        self.assertEqual(impacted(r), {"x.py"})

    def test_depth_limit_reports_partial(self):
        files = {"m0.py": "def f():\n    return 0\n"}
        for i in range(1, 8):
            files["m%d.py" % i] = "from m%d import f as prev\n\n\ndef f():\n    return prev()\n" % (i - 1)
        repo = make_repo(files)
        _c, r = analyze(["analyze", "--repo", repo, "--symbol", "m0.py::f", "--max-depth", "3"])
        self.assertEqual(r["status"]["state"], "partial")
        self.assertTrue(any("max-depth" in x for x in r["status"]["reasons"]))
        self.assertEqual(impacted(r), {"m1.py", "m2.py", "m3.py"})
        _c, full = analyze(["analyze", "--repo", repo, "--symbol", "m0.py::f"])
        self.assertEqual(len(impacted(full)), 7)
        self.assertEqual(full["status"]["state"], "complete")

    def test_module_level_change_reaches_all_importers(self):
        repo = self._repo({
            "config.py": "SETTINGS = {}\n\n\ndef load():\n    return SETTINGS\n\n\nload()\n",
            "a.py": "import config\n\n\ndef a():\n    return 1\n",
            "b.py": "from a import a\n\n\ndef b():\n    return a()\n",
        })
        write_files(repo, {"config.py": "SETTINGS = {}\n\n\ndef load():\n    return SETTINGS\n\n\nload()\nprint('side effect')\n"})
        _c, r = analyze(["analyze", "--repo", repo, "--worktree"])
        self.assertEqual(impacted(r, "direct"), {"a.py"})
        self.assertEqual(impacted(r, "transitive"), {"b.py"})
        modes = {n["node"]: n["mode"] for n in r["impact"]["nodes"]}
        self.assertEqual(modes["file:a.py"], "whole")

    def test_comment_only_change_has_no_impact(self):
        repo = self._repo({"m.py": "def f():\n    return 1\n", "u.py": "from m import f\n\n\ndef g():\n    return f()\n"})
        write_files(repo, {"m.py": "# explain f\ndef f():\n    return 1\n"})
        _c, r = analyze(["analyze", "--repo", repo, "--worktree"])
        self.assertEqual(impacted(r), set())
        self.assertTrue(r["changes"]["files"][0].get("cosmetic_only"))

    def test_removed_symbol_breaks_importers(self):
        repo = self._repo({
            "lib.py": "def keep():\n    return 1\n\n\ndef old():\n    return 2\n",
            "use.py": "from lib import old\n\n\ndef run():\n    return old()\n",
            "other.py": "from lib import keep\n\n\ndef run():\n    return keep()\n",
        })
        write_files(repo, {"lib.py": "def keep():\n    return 1\n"})
        _c, r = analyze(["analyze", "--repo", repo, "--worktree"])
        self.assertEqual(changed_symbols_of(r), {("lib.py", "old"): "removed"})
        self.assertEqual(impacted(r), {"use.py"})
        modes = {n["node"]: n["mode"] for n in r["impact"]["nodes"]}
        self.assertEqual(modes["file:use.py"], "broken")
        self.assertTrue(any(f["category"] == "broken_reference" for f in r["findings"]))
        self.assertEqual(r["graph_delta"]["counts"]["broken_references"] >= 1, True)

    def test_mutation_removing_an_edge_changes_the_impact_set(self):
        base = {
            "core.py": "def f():\n    return 1\n",
            "mid.py": "from core import f\n\n\ndef g():\n    return f()\n",
            "top.py": "from mid import g\n\n\ndef h():\n    return g()\n",
        }
        _c, r1 = analyze(["analyze", "--repo", make_repo(base), "--symbol", "core.py::f"])
        mutated = dict(base, **{"top.py": "def h():\n    return 0\n"})
        _c, r2 = analyze(["analyze", "--repo", make_repo(mutated), "--symbol", "core.py::f"])
        self.assertEqual(impacted(r1), {"mid.py", "top.py"})
        self.assertEqual(impacted(r2), {"mid.py"})
        cyclic = dict(base, **{"core.py": "from top import h\n\n\ndef f():\n    return 1\n\n\ndef loop():\n    return h()\n"})
        _c, r3 = analyze(["analyze", "--repo", make_repo(cyclic), "--symbol", "core.py::f"])
        self.assertEqual(r3["status"]["state"], "complete")
        self.assertEqual(impacted(r3), {"mid.py", "top.py"})


def changed_symbols_of(report):
    return {(s["path"], s["name"]): s["change"] for s in report["changes"]["symbols"]}


if __name__ == "__main__":
    unittest.main()
