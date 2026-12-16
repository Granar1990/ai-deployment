import tempfile
import unittest

from bptools.bundle import Bundle, load_bundle
from bptools.harden import harden_fuzz, harden_static
from tests.fixture import export_all

CONTRACT = '''"""m."""
LIMIT = 3

def f(a: int, b: int = 0) -> int:
    """Add. Raises ValueError if a is negative."""
    raise NotImplementedError

class K:
    def go(self, x: str) -> str:
        """Go."""
        raise NotImplementedError
'''


def bundle_with(impl, contract=CONTRACT):
    return Bundle({"job": {"job_id": "j", "state": "ACCEPTED"},
                   "plan": {"skeleton": {"m/__init__.py": "", "m/core.py": contract}},
                   "units": [{"unit_id": "I-core", "kind": "impl", "target_path": "m/core.py", "state": "INTEGRATED",
                              "spec": {"contract": contract, "module_path": "m/core.py"},
                              "result": {"files": {"m/core.py": impl}}}]})


def rules(findings):
    return sorted({f.rule for f in findings})


GOOD = '''LIMIT = 3

def f(a: int, b: int = 0) -> int:
    if a < 0:
        raise ValueError("negative")
    return a + b

class K:
    def go(self, x: str) -> str:
        return x
'''


class HardenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_clean_module(self):
        self.assertEqual(harden_static(bundle_with(GOOD)), [])
        self.assertEqual(harden_static(self.bundles["ok-job"]), [])

    def test_static_rules(self):
        cases = {
            "mutable-default": GOOD + "\ndef g(x=[]):\n    return x\n",
            "dangerous-call": GOOD + "\nimport subprocess\ndef g(c):\n    return subprocess.run(c, shell=True)\n",
            "bare-except": GOOD + "\ndef g():\n    try:\n        return 1\n    except:\n        return 2\n",
            "missing-public": GOOD.replace("LIMIT = 3\n", ""),
            "signature-drift": GOOD.replace("def f(a: int, b: int = 0)", "def f(b: int, a: int = 0)"),
            "stub-left": GOOD.replace("        return x\n", "        raise NotImplementedError\n"),
            "impl-syntax": "def f(:\n",
        }
        for rule, impl in cases.items():
            self.assertIn(rule, rules(harden_static(bundle_with(impl))), rule)
        self.assertIn("dangerous-call", rules(harden_static(bundle_with(GOOD + "\ndef g(s):\n    return eval(s)\n"))))

    def test_missing_method_and_required_optional(self):
        got = harden_static(bundle_with(GOOD.replace("    def go(self, x: str) -> str:\n        return x\n",
                                                     "    pass\n")))
        self.assertEqual([f.where for f in got if f.rule == "missing-public"], ["m/core.py::K.go"])
        got = harden_static(bundle_with(GOOD.replace("b: int = 0", "b: int")))
        self.assertIn("signature-drift", rules(got))

    def test_nothing_to_check(self):
        self.assertEqual(rules(harden_static(self.bundles["no-plan"])), ["nothing-to-check"])

    def test_fuzz_finds_the_forbidden_exception(self):
        got = harden_fuzz(self.bundles["ok-job"])
        bad = [f for f in got if f.rule == "forbidden-exception"]
        self.assertEqual([f.where for f in bad], ["shop/pricing.py::unit_price"])
        self.assertEqual(bad[0].data["args"][1], 0)
        skipped = next(f for f in got if f.rule == "fuzz-skipped")
        self.assertIn("shop/pricing.py::total", skipped.data["skipped"])
        self.assertNotIn("undocumented-exception", [f.rule for f in got if "discount" in f.where])

    def test_fuzz_reports_undocumented_exceptions_and_hangs(self):
        impl = GOOD.replace("    return a + b\n", "    while b == 10:\n        pass\n    return [1, 2][a]\n")
        got = harden_fuzz(bundle_with(impl), timeout_s=60, cpu_s=60)
        self.assertIn("undocumented-exception", rules(got))   # IndexError for large a
        self.assertIn("fuzz-timeout", rules(got))             # b == 10 never returns

    def test_fuzz_skips_incomplete_trees(self):
        self.assertEqual(rules(harden_fuzz(self.bundles["lost-blob"])), ["incomplete-tree"])


if __name__ == "__main__":
    unittest.main()
