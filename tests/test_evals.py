"""Runs the executable evaluation scripts under evals/ (mutation testing)."""

import json
import os
import subprocess
import sys
import unittest

from tests.helpers import REPO_ROOT


class MutationEvalTests(unittest.TestCase):
    def test_every_mutation_is_detected(self):
        script = os.path.join(REPO_ROOT, "evals", "mutation", "run_mutation.py")
        res = subprocess.run([sys.executable, script, "--json"], capture_output=True, timeout=600)
        self.assertEqual(res.returncode, 0, res.stdout.decode() + res.stderr.decode())
        summary = json.loads(res.stdout.decode())
        self.assertTrue(summary["all_detected"])
        self.assertGreaterEqual(len(summary["mutations"]), 4)


if __name__ == "__main__":
    unittest.main()
