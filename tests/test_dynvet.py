import tempfile
import time
import unittest

from bptools.bundle import load_bundle
from bptools.dynvet import mutation_run, skeleton_run
from bptools.mutate import mutants
from bptools.runner import run_tests, write_tree
from tests.fixture import export_all


class DynVetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_run_tests_green(self):
        res = run_tests(self.bundles["ok-job"].tree())
        self.assertTrue(res.green, res.output)
        self.assertEqual(len(res.tests), 11)
        self.assertIn("tests.test_cart.CartTests.test_add", res.tests)

    def test_failures_and_import_errors_are_reported_per_test(self):
        res = run_tests({"tests/test_a.py": "import unittest\nclass T(unittest.TestCase):\n"
                                            "    def test_f(self):\n        self.assertEqual(1, 2)\n",
                         "tests/test_b.py": "import nope\n"})
        self.assertEqual(res.status, "ok")
        self.assertEqual(res.tests["tests.test_a.T.test_f"], "fail")
        self.assertIn("error", res.tests.values())
        self.assertFalse(res.green)

    def test_hanging_test_is_killed(self):
        start = time.time()
        res = run_tests({"tests/test_h.py": "import unittest\nclass T(unittest.TestCase):\n"
                                            "    def test_h(self):\n        while True:\n            pass\n"},
                        timeout_s=2)
        self.assertEqual(res.status, "timeout")
        self.assertLess(time.time() - start, 7)

    def test_paths_cannot_escape(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            write_tree({"../evil.py": "x = 1\n"}, tmp)

    def test_mutants(self):
        ms = mutants("def f(a, b):\n    return a + b\n")
        self.assertIn("arith", [m.op for m in ms])
        self.assertTrue(any("a - b" in m.source for m in ms))
        for m in ms:
            compile(m.source, "<m>", "exec")

    def test_mutants_leave_stubs_and_docstrings_alone(self):
        self.assertEqual(mutants('def f(a: int) -> int:\n    """Adds 1 + 1."""\n    raise NotImplementedError\n'), [])
        self.assertEqual(mutants("def broken(:\n"), [])

    def test_mutant_limit(self):
        src = "def f(a):\n" + "".join(f"    a = a + {i}\n" for i in range(50)) + "    return a\n"
        self.assertEqual(len(mutants(src, limit=10)), 10)

    def test_skeleton_run_flags_vacuous_tests(self):
        fs = skeleton_run(self.bundles["bad-tests"])
        ids = [f.where for f in fs if f.rule == "vacuous-test"]
        self.assertEqual(ids, ["tests.test_acceptance.AcceptanceTests.test_callable",
                               "tests.test_acceptance.AcceptanceTests.test_public_names_same_objects"])
        self.assertEqual(skeleton_run(self.bundles["ok-job"]), [])
        self.assertEqual(skeleton_run(self.bundles["no-plan"]), [])

    def test_mutation_run_finds_the_undertested_function(self):
        summary, fs = mutation_run(self.bundles["ok-job"], jobs=4)
        pricing = summary["shop/pricing.py"]
        self.assertGreater(pricing["killed"], 0)
        self.assertTrue(pricing["survived"])
        self.assertGreater(summary["shop/cart.py"]["mutants"], 0)
        self.assertTrue(all(f.rule in ("weak-tests", "mutation-score") for f in fs))

    def test_mutation_run_needs_a_green_baseline(self):
        summary, fs = mutation_run(self.bundles["bad-tests"])
        self.assertEqual((summary, [f.rule for f in fs]), ({}, ["baseline-red"]))

    def test_mutation_run_skips_incomplete_trees(self):
        _, fs = mutation_run(self.bundles["lost-blob"])
        self.assertEqual([f.rule for f in fs], ["incomplete-tree"])


if __name__ == "__main__":
    unittest.main()
