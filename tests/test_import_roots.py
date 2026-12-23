"""Python packages and modules that live outside the usual import roots.

Expected links are written by hand from how Python itself would resolve each import: a script sees its own folder
first, and test runners or path settings make a package importable from wherever its folder is.
"""
import json
import unittest

from tests.helpers import make_repo, run_inproc


def dependents(repo, target):
    result = run_inproc(["dependents", "--repo", repo, "--target", target, "--format", "json"])
    return result[0], json.loads(result[1])


def by_class(rep):
    out = {}
    for f in rep["impact"]["files"]:
        out[f["path"]] = f.get("class") or f.get("classification")
    return out


LAYOUT = {
    "skills/tool/scripts/tool.py": "import sys\nfrom tool_lib.cli import main\n\nmain()\n",
    "skills/tool/scripts/tool_lib/__init__.py": "",
    "skills/tool/scripts/tool_lib/cli.py": "from . import clean\n\n\ndef main():\n    return clean.run()\n",
    "skills/tool/scripts/tool_lib/clean.py": "def run():\n    return 1\n",
    "tests/__init__.py": "",
    "tests/test_clean.py": "from tool_lib import clean\n\n\ndef test_run():\n    assert clean.run() == 1\n",
    "tests/test_direct.py": "import tool_lib.clean\n\n\ndef test_run():\n    assert tool_lib.clean.run() == 1\n",
}


class PackageOutsideKnownRoots(unittest.TestCase):
    def test_every_importer_is_listed(self):
        repo = make_repo(LAYOUT)
        code, rep = dependents(repo, "skills/tool/scripts/tool_lib/clean.py")
        self.assertEqual(code, 0)
        found = by_class(rep)
        self.assertEqual(set(found), {"skills/tool/scripts/tool_lib/cli.py", "skills/tool/scripts/tool.py",
                                      "tests/test_clean.py", "tests/test_direct.py"})
        # A script really does see its own folder; a match by package name is labelled as inferred.
        self.assertEqual(found["skills/tool/scripts/tool_lib/cli.py"], "direct")
        self.assertEqual(found["skills/tool/scripts/tool.py"], "transitive")
        self.assertEqual(found["tests/test_clean.py"], "potential_runtime")

    def test_nearest_package_wins_when_a_name_repeats(self):
        repo = make_repo({
            "services/a/app/__init__.py": "", "services/a/app/main.py": "def go():\n    return 'a'\n",
            "services/b/app/__init__.py": "", "services/b/app/main.py": "def go():\n    return 'b'\n",
            "services/a/tests/test_main.py": "from app.main import go\n\n\ndef test_go():\n    assert go() == 'a'\n",
        })
        self.assertIn("services/a/tests/test_main.py", by_class(dependents(repo, "services/a/app/main.py")[1]))
        self.assertNotIn("services/a/tests/test_main.py", by_class(dependents(repo, "services/b/app/main.py")[1]))

    def test_an_ambiguous_name_is_reported_and_not_guessed(self):
        repo = make_repo({
            "one/app/__init__.py": "", "one/app/main.py": "def go():\n    return 1\n",
            "two/app/__init__.py": "", "two/app/main.py": "def go():\n    return 2\n",
            "checks/test_main.py": "from app.main import go\n",
        })
        _, rep = dependents(repo, "one/app/main.py")
        self.assertNotIn("checks/test_main.py", by_class(rep))
        notes = [u for u in rep["uncertainties"] if u.get("path") == "checks/test_main.py"]
        self.assertTrue(notes, rep["uncertainties"])


class SiblingModules(unittest.TestCase):
    def test_script_folder_siblings_are_direct(self):
        repo = make_repo({
            "tools/build.py": "import common\nfrom steps import pack\n\ncommon.log(pack.run())\n",
            "tools/common.py": "def log(x):\n    print(x)\n",
            "tools/steps/__init__.py": "", "tools/steps/pack.py": "def run():\n    return 1\n",
            "checks/helpers.py": "def make():\n    return 1\n",
            "checks/test_make.py": "from helpers import make\n\n\ndef test_make():\n    assert make() == 1\n",
        })
        self.assertEqual(by_class(dependents(repo, "tools/common.py")[1]), {"tools/build.py": "direct"})
        self.assertEqual(by_class(dependents(repo, "tools/steps/pack.py")[1]), {"tools/build.py": "direct"})
        self.assertEqual(by_class(dependents(repo, "checks/helpers.py")[1]), {"checks/test_make.py": "direct"})

    def test_a_package_member_does_not_see_siblings_as_top_level(self):
        repo = make_repo({
            "lib/__init__.py": "", "lib/requests.py": "X = 1\n", "lib/client.py": "import requests\n\nrequests.get('x')\n",
            "requirements.txt": "requests==2.32.0\n",
        })
        self.assertNotIn("lib/client.py", by_class(dependents(repo, "lib/requests.py")[1]))

    def test_third_party_and_stdlib_imports_stay_external(self):
        repo = make_repo({
            "app.py": "import json\nimport requests\n\nrequests.get(json.dumps({}))\n",
            "vendored_docs/requests/__init__.py": "Y = 1\n", "requirements.txt": "requests==2.32.0\n",
            "tools/json.py": "Z = 1\n",
        })
        self.assertEqual(by_class(dependents(repo, "tools/json.py")[1]), {})


if __name__ == "__main__":
    unittest.main()
