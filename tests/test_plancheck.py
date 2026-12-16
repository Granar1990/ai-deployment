import copy
import tempfile
import unittest

from bptools.bundle import Bundle, load_bundle
from bptools.contracts import parse_contract
from bptools.plancheck import calibrate, plancheck, predict_lines
from tests.fixture import export_all


def rules(findings, severity=None):
    return sorted({f.rule for f in findings if severity is None or f.severity == severity})


class PlanCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def mutated(self, job="ok-job"):
        return copy.deepcopy(self.bundles[job].doc)

    def test_clean_job_has_no_errors_or_warnings(self):
        self.assertEqual(plancheck(self.bundles["ok-job"]), [])

    def test_oversized_unit_is_flagged(self):
        fs = [f for f in plancheck(self.bundles["big-unit"]) if f.rule == "size-risk"]
        self.assertEqual([(f.where, f.severity) for f in fs], [("report/render.py", "error")])
        self.assertGreaterEqual(fs[0].data["predicted"], 350)

    def test_dep_contract_drift(self):
        doc = self.mutated()
        cart = next(u for u in doc["units"] if u["unit_id"] == "I-cart")
        cart["spec"]["dep_contracts"]["shop/pricing.py"] += "\ndef extra() -> int: ...\n"
        self.assertIn("dep-contract-drift", rules(plancheck(Bundle(doc)), "error"))

    def test_import_unresolved(self):
        doc = self.mutated()
        for u in doc["units"]:
            if u["spec"]["module_path"] == "shop/cart.py":
                u["spec"]["contract"] = u["spec"]["contract"].replace("import total", "import grand_total")
        fs = [f for f in plancheck(Bundle(doc)) if f.rule == "import-unresolved"]
        self.assertTrue(fs and "grand_total" in fs[0].message)

    def test_import_cycle(self):
        doc = self.mutated()
        for u in doc["units"]:
            if u["spec"]["module_path"] == "shop/pricing.py":
                u["spec"]["contract"] += "\nfrom shop.cart import Cart\n"
        self.assertIn("import-cycle", rules(plancheck(Bundle(doc)), "error"))

    def test_name_shadow(self):
        doc = self.mutated()
        doc["plan"]["skeleton"]["shop/total.py"] = "def total(x: float) -> float: ...\n"
        self.assertIn("name-shadow", rules(plancheck(Bundle(doc))))

    def test_bad_contract_does_not_stop_other_checks(self):
        doc = self.mutated("big-unit")
        doc["plan"]["skeleton"]["report/broken.py"] = "def oops(:\n"
        got = rules(plancheck(Bundle(doc)))
        self.assertIn("contract-syntax", got)
        self.assertIn("size-risk", got)

    def test_no_plan(self):
        self.assertEqual(rules(plancheck(self.bundles["no-plan"])), ["nothing-to-check"])

    def test_no_test_unit(self):
        doc = self.mutated()
        doc["units"] = [u for u in doc["units"] if u["unit_id"] != "T-cart"]
        fs = [f for f in plancheck(Bundle(doc)) if f.rule == "no-test-unit"]
        self.assertEqual([f.where for f in fs], ["shop/cart.py"])

    def test_calibrate(self):
        model = calibrate(list(self.bundles.values()))
        self.assertGreaterEqual(model["n"], 2)
        self.assertGreater(model["per_function"], 0)
        api = parse_contract("def f(a: int) -> int: ...\n")
        self.assertGreater(predict_lines(api, "", model), 0)


if __name__ == "__main__":
    unittest.main()
