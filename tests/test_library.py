import copy
import os
import tempfile
import unittest

from bptools.bundle import Bundle, load_bundle
from bptools.library import Library, contract_key
from tests.fixture import export_all


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.lib = Library(self.dir.name)

    def test_key_ignores_layout_but_not_meaning(self):
        a = 'def f(x: int) -> int:\n    """Double."""\n    raise NotImplementedError\n'
        b = '# note\ndef f(x: int) -> int:\n\n    """Double."""\n    raise NotImplementedError\n'
        c = a.replace("Double", "Triple")
        self.assertEqual(contract_key(a), contract_key(b))
        self.assertNotEqual(contract_key(a), contract_key(c))
        self.assertNotEqual(contract_key(a), contract_key(a, {"dep.py": c}))

    def test_only_accepted_model_written_jobs_contribute(self):
        self.assertEqual(self.lib.add(self.bundles["bad-tests"]), [])
        self.assertEqual(self.lib.add(self.bundles["big-unit"]), [])
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        doc["job"]["tokens_used"], doc["attempts"], doc["events"] = 0, [], []
        self.assertEqual(self.lib.add(Bundle(doc)), [])
        self.assertEqual(self.lib.parts(), [])

    def test_add_then_exact_reuse(self):
        keys = self.lib.add(self.bundles["ok-job"])
        self.assertEqual(len(keys), 2)
        part = self.lib.get(keys[0])
        self.assertIn("def ", part["code"])
        self.assertIn("unittest", part["tests"])
        m = Library(self.dir.name).match(self.bundles["ok-job"])
        self.assertEqual({v["reuse"] for v in m.values()}, set(keys))
        self.assertEqual(self.lib.add(self.bundles["ok-job"]), [])          # idempotent

    def test_second_accepted_build_adds_evidence_not_a_copy(self):
        self.lib.add(self.bundles["ok-job"])
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        doc["job"]["job_id"] = "ok-again"
        self.assertEqual(len(self.lib.add(Bundle(doc))), 2)
        self.assertEqual(len(self.lib.parts()), 2)
        self.assertEqual(self.lib.parts()[0]["jobs"], ["ok-job", "ok-again"])

    def test_changed_contract_gets_examples_not_reuse(self):
        self.lib.add(self.bundles["ok-job"])
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        extra = '\n\ndef tax(price: float) -> float:\n    """Tax."""\n    raise NotImplementedError\n'
        for u in doc["units"]:
            if u["spec"]["module_path"] == "shop/pricing.py":
                u["spec"]["contract"] += extra
            for dep in u["spec"]["dep_contracts"]:
                u["spec"]["dep_contracts"][dep] += extra
        m = self.lib.match(Bundle(doc))
        self.assertIsNone(m["shop/pricing.py"]["reuse"])
        self.assertEqual(m["shop/pricing.py"]["examples"][0]["module_path"], "shop/pricing.py")
        self.assertIsNone(m["shop/cart.py"]["reuse"])       # its neighbour changed, so it is not the same part

    def test_relevant_and_empty(self):
        self.assertEqual(self.lib.relevant("a shop with prices and discount"), [])
        self.assertEqual(self.lib.match(self.bundles["ok-job"])["shop/cart.py"]["examples"], [])
        self.lib.add(self.bundles["ok-job"])
        got = self.lib.relevant("compute the total price and a discount for a cart")
        self.assertTrue(got)
        self.assertEqual(self.lib.relevant("matrix inversion and eigenvalues"), [])

    def test_damaged_part_is_skipped(self):
        keys = self.lib.add(self.bundles["ok-job"])
        with open(os.path.join(self.dir.name, keys[0], "part.json"), "w") as f:
            f.write("{broken")
        self.assertEqual(len(Library(self.dir.name).parts()), 1)


if __name__ == "__main__":
    unittest.main()
