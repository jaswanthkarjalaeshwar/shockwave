"""Checks that evaluation assets are well-formed (activation sets have at least 10 queries each)."""

import json
import os
import unittest

from tests.helpers import REPO_ROOT


class EvalAssetTests(unittest.TestCase):
    def load(self, *parts):
        with open(os.path.join(REPO_ROOT, "evals", *parts), encoding="utf-8") as fh:
            return json.load(fh)

    def test_activation_sets(self):
        pos = self.load("activation", "should_trigger.json")["queries"]
        neg = self.load("activation", "should_not_trigger.json")
        self.assertGreaterEqual(len(pos), 10)
        self.assertGreaterEqual(len(neg["queries"]), 10)
        self.assertTrue(set(neg["near_misses"]) <= set(neg["queries"]))
        self.assertFalse(set(pos) & set(neg["queries"]))

    def test_scenarios_reference_existing_tests(self):
        adv = self.load("adversarial", "scenarios.json")["scenarios"]
        names = set()
        for f in os.listdir(os.path.join(REPO_ROOT, "tests")):
            if f.endswith(".py"):
                with open(os.path.join(REPO_ROOT, "tests", f), encoding="utf-8") as fh:
                    names.update(line.split("def ")[1].split("(")[0] for line in fh if line.strip().startswith("def test_"))
        for s in adv:
            if "test" in s:
                self.assertIn(s["test"], names, s["id"])


if __name__ == "__main__":
    unittest.main()
