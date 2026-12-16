import unittest

from bptools.contracts import ContractError, module_name, parse_contract
from tests.fixture import CART_CONTRACT, PRICING_CONTRACT


class ContractTests(unittest.TestCase):
    def test_float_function_never_returns_none(self):
        api = parse_contract(PRICING_CONTRACT)
        self.assertFalse(api.functions["total"].may_return_none)
        self.assertEqual(api.constants, ["TAX_RATE"])

    def test_optional_and_missing_annotations_may_return_none(self):
        api = parse_contract("def a() -> int | None: ...\ndef b(): ...\ndef c() -> 'Optional[int]': ...\n"
                             "def d() -> None: ...\n")
        for name in "abcd":
            self.assertTrue(api.functions[name].may_return_none, name)

    def test_raises_and_never_raises(self):
        f = parse_contract(PRICING_CONTRACT).functions["unit_price"]
        self.assertEqual(f.raises, {"ValueError"})
        self.assertEqual(f.never_raises, {"ZeroDivisionError"})
        g = parse_contract('def g(x: str) -> float:\n    """Raises ValueError for bad input. '
                           'Never raises ZeroDivisionError or SyntaxError."""\n').functions["g"]
        self.assertEqual(g.raises, {"ValueError"})
        self.assertEqual(g.never_raises, {"ZeroDivisionError", "SyntaxError"})

    def test_method_arity_excludes_self(self):
        add = parse_contract(CART_CONTRACT).classes["Cart"].methods["add"]
        self.assertEqual((add.min_args, add.max_args), (2, 2))
        self.assertEqual(add.kwargs, {"name", "price"})

    def test_defaults_and_varargs(self):
        api = parse_contract("def f(a, b=1, *rest, key=None, **kw): ...\n")
        f = api.functions["f"]
        self.assertEqual((f.min_args, f.max_args), (1, None))
        self.assertTrue(f.any_kwargs)
        self.assertIn("key", f.kwargs)

    def test_imports_recorded(self):
        api = parse_contract(CART_CONTRACT)
        self.assertEqual(api.imports["total"], ("shop.pricing", "total"))
        self.assertNotIn("annotations", api.imports)

    def test_syntax_error_has_line(self):
        with self.assertRaises(ContractError) as cm:
            parse_contract("def ok(): ...\ndef broken(:\n")
        self.assertEqual(cm.exception.lineno, 2)

    def test_module_name(self):
        self.assertEqual(module_name("shop/cart.py"), "shop.cart")
        self.assertEqual(module_name("shop/__init__.py"), "shop")


if __name__ == "__main__":
    unittest.main()
