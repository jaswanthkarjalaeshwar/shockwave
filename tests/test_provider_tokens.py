"""Provider tokens assigned to neutral names must be masked; ordinary identifiers must stay readable.

Token-shaped strings are built at runtime so no secret-like literal is committed.
"""
import unittest

from tests import helpers  # noqa: F401  (puts the skill scripts on sys.path)
from blast_radius_lib import sanitize

CASES = [
    ("npm_", "A1b2" * 9),
    ("glpat-", "Xy9_" * 5),
    ("hf_", "aBcD" * 9),
    ("SG.", "abcdEFGH1234ijkl" + "." + "MNOPqrst5678uvwxYZ0123456789abcdefghijklm"),
    ("pypi-AgE", "IcHlwaS5vcmc" + "x1" * 25),
    ("shpat_", "0123456789abcdef" * 2),
    ("dop_v1_", "0123456789abcdef" * 4),
]


def _redacted(line):
    return sanitize.redact(line)[0]


class ProviderTokens(unittest.TestCase):
    def test_masked_under_neutral_names(self):
        for prefix, body in CASES:
            secret = prefix + body
            for line in ('value = "%s"' % secret, "x = %s" % secret, "configure(thing='%s')" % secret,
                         "glued" + secret):
                with self.subTest(prefix=prefix, line=line[:20]):
                    self.assertNotIn(secret, _redacted(line))

    def test_ordinary_identifiers_unchanged(self):
        for line in ("import numpy as np", "def hf_loader(): pass", "SG.build()", "npm_install_step = 3",
                     "shipping_total = 12", "dop_count = 2"):
            with self.subTest(line=line):
                self.assertEqual(_redacted(line), line)


if __name__ == "__main__":
    unittest.main()
