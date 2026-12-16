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
        b = 'def f(x: int)   ->   int:\n\n    """Double."""\n    raise NotImplementedError\n'
        c = a.replace("Double", "Triple")
        self.assertEqual(contract_key(a), contract_key(b))
        self.assertNotEqual(contract_key(a), contract_key(c))
        self.assertNotEqual(contract_key(a), contract_key(a, {"dep.py": c}))
        self.assertNotEqual(contract_key(a), contract_key("# x must be even\n" + a))    # comments can carry spec
        self.assertNotEqual(contract_key(a, {"one.py": c}), contract_key(a, {"two.py": c}))
        self.assertNotEqual(contract_key(a, {}), contract_key(a, None))                 # none vs. unknown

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
        got = self.lib.relevant("A shop cart with total price and discount")
        self.assertEqual(self.lib.relevant("a module with a file path and a record"), [])
        self.assertTrue(got)
        self.assertEqual(self.lib.relevant("matrix inversion and eigenvalues"), [])

    def test_damaged_part_is_skipped(self):
        keys = self.lib.add(self.bundles["ok-job"])
        with open(os.path.join(self.dir.name, keys[0], "part.json"), "w") as f:
            f.write("{broken")
        self.assertEqual(len(Library(self.dir.name).parts()), 1)


    def test_unknown_neighbours_mean_no_reuse_and_no_entry(self):
        self.lib.add(self.bundles["ok-job"])
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        for u in doc["units"]:
            del u["spec"]["dep_contracts"]
        for m in doc["plan"]["plan"]["modules"]:
            m["depends_on"] = ["shop/missing.py"]
        b = Bundle(doc)
        m = self.lib.match(b)
        self.assertTrue(all(v["reuse"] is None and v["deps_known"] is False for v in m.values()))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(Library(tmp).add(b), [])

    def test_a_different_accepted_implementation_is_recorded(self):
        self.lib.add(self.bundles["ok-job"])
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        doc["job"]["job_id"] = "ok-other"
        for u in doc["units"]:
            if u["target_path"] == "shop/pricing.py":
                u["result"]["files"]["shop/pricing.py"] += "\n# second take\n"
        self.lib.add(Bundle(doc))
        alts = [p.get("alternates") or [] for p in self.lib.parts()]
        self.assertEqual(sorted(len(a) for a in alts), [0, 1])
        self.assertEqual([a["job"] for a in max(alts, key=len)], ["ok-other"])


if __name__ == "__main__":
    unittest.main()
