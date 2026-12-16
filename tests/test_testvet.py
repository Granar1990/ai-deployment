import tempfile
import unittest

from bptools.bundle import Bundle, load_bundle
from bptools.contracts import parse_all
from bptools.testvet import testvet, vet_test_source
from tests.fixture import CART_CONTRACT, INIT, PRICING_CONTRACT, export_all

APIS, _ = parse_all({"shop/__init__.py": INIT, "shop/pricing.py": PRICING_CONTRACT, "shop/cart.py": CART_CONTRACT})


def vet(body, header="import unittest\nimport shop\nimport shop.pricing\nfrom shop.cart import Cart\n"
                     "from shop.pricing import discount, total, unit_price\n"):
    src = header + "\nclass T(unittest.TestCase):\n" + "".join("    " + line + "\n" for line in body.splitlines())
    return vet_test_source(src, "tests/test_x.py", APIS)


def by_rule(findings):
    out = {}
    for f in findings:
        out.setdefault(f.rule, []).append(f)
    return out


class TestVetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_bad_acceptance_tests_are_caught(self):
        got = by_rule(testvet(self.bundles["bad-tests"]))
        where = lambda rule: [f.where.split("::")[1] for f in got.get(rule, [])]
        self.assertEqual(where("expects-none"), ["AcceptanceTests.test_total_returns_none"])
        self.assertEqual(where("identity-on-export"), ["AcceptanceTests.test_public_names_same_objects"])
        self.assertEqual(where("no-assert"), ["AcceptanceTests.test_nothing"])
        self.assertEqual(where("contradiction"), ["AcceptanceTests.test_discount_ten_again"])

    def test_clean_job_is_clean(self):
        self.assertEqual(testvet(self.bundles["ok-job"]), [])

    def test_expects_none_variants(self):
        for line in ("self.assertEqual(total([1.0]), None)", "self.assertEqual(None, total([1.0]))",
                     "self.assertIs(shop.pricing.total([1.0]), None)", "assert total([1.0]) is None",
                     "self.assertIsNone(shop.total([1.0]))", "self.assertIsNone(Cart().total())"):
            got = by_rule(vet("def test_a(self):\n    " + line))
            self.assertIn("expects-none", got, line)

    def test_none_is_fine_where_the_contract_allows_it(self):
        got = by_rule(vet("def test_a(self):\n    c = Cart()\n    self.assertIsNone(c.add('a', 1.0))"))
        self.assertNotIn("expects-none", got)

    def test_instance_tracking_through_setup(self):
        got = by_rule(vet("def setUp(self):\n    self.cart = Cart()\n"
                          "def test_a(self):\n    self.assertIsNone(self.cart.count())"))
        self.assertIn("expects-none", got)

    def test_unknown_name(self):
        got = by_rule(vet("def test_a(self):\n    self.assertEqual(shop.pricing.vat(1.0), 1.2)"))
        self.assertIn("unknown-name", got)
        got = by_rule(vet_test_source("from shop.pricing import vat\n", "tests/t.py", APIS))
        self.assertIn("unknown-name", got)

    def test_bad_arity(self):
        got = by_rule(vet("def test_a(self):\n    self.assertEqual(discount(1.0), 1.0)\n"
                          "def test_b(self):\n    self.assertEqual(discount(1.0, 2.0, 3.0), 1.0)\n"
                          "def test_c(self):\n    self.assertEqual(discount(1.0, pct=2.0), 1.0)\n"
                          "def test_d(self):\n    self.assertEqual(discount(1.0, percent=2.0), 0.98)\n"
                          "def test_e(self):\n    with self.assertRaises(TypeError):\n        discount(1.0)"))
        self.assertEqual(sorted(f.where.split(".")[-1] for f in got["bad-arity"]), ["test_a", "test_b", "test_c"])

    def test_raises_rules(self):
        got = by_rule(vet("def test_a(self):\n    with self.assertRaises(ZeroDivisionError):\n        unit_price(1.0, 0)\n"
                          "def test_b(self):\n    with self.assertRaises(KeyError):\n        unit_price(1.0, 0)\n"
                          "def test_c(self):\n    with self.assertRaises(ValueError):\n        unit_price(1.0, 0)\n"
                          "def test_d(self):\n    self.assertRaises(ZeroDivisionError, unit_price, 1.0, 0)\n"
                          "def test_e(self):\n    with self.assertRaises(Exception):\n        unit_price(1.0, 0)"))
        self.assertEqual(sorted(f.where.split(".")[-1] for f in got["raises-forbidden"]), ["test_a", "test_d"])
        self.assertEqual([f.where.split(".")[-1] for f in got["raises-undocumented"]], ["test_b"])

    def test_identity_through_getattr_on_a_package(self):
        got = by_rule(vet("def test_a(self):\n    for name, target in (('total', shop.pricing.total),):\n"
                          "        self.assertIs(getattr(shop, name), target)"))
        self.assertIn("identity-on-export", got)
        got = by_rule(vet("def test_a(self):\n    x = object()\n    self.assertIs(x, x)"))
        self.assertNotIn("identity-on-export", got)

    def test_exceptions_documented_in_other_words(self):
        from bptools.contracts import parse_contract
        f = parse_contract('def f(t: str) -> float:\n    """Propagates ValueError unchanged for malformed input. '
                           'Raises TypeError if t is not a str. Never raises KeyError."""\n').functions["f"]
        self.assertEqual((f.raises, f.never_raises), ({"ValueError", "TypeError"}, {"KeyError"}))

    def test_helper_methods_count_as_assertions(self):
        got = by_rule(vet("def check(self, x):\n    self.assertEqual(x, 1.0)\n"
                          "def test_a(self):\n    self.check(total([1.0]))"))
        self.assertNotIn("no-assert", got)

    def test_methods_are_not_compared_for_contradictions(self):
        got = by_rule(vet("def test_a(self):\n    self.assertEqual(Cart().count(), 0)\n"
                          "def test_b(self):\n    self.assertEqual(total([1.0]), 1)\n"
                          "def test_c(self):\n    self.assertEqual(total([1.0]), 1.0)"))
        self.assertNotIn("contradiction", got)

    def test_unparsable_test_file_is_reported_and_others_still_vetted(self):
        doc = dict(self.bundles["bad-tests"].doc)
        doc["units"] = [dict(u) for u in doc["units"]]
        for u in doc["units"]:
            if u["unit_id"] == "T-cart":
                u["result"] = {"files": {"tests/test_cart.py": "def broken(:\n"}}
        got = by_rule(testvet(Bundle(doc)))
        self.assertIn("test-syntax", got)
        self.assertIn("expects-none", got)

    def test_nothing_to_check(self):
        self.assertEqual([f.rule for f in testvet(self.bundles["no-plan"])], ["nothing-to-check"])


if __name__ == "__main__":
    unittest.main()
