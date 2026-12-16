"""Synthetic controller database and blob store in the real schema.

Nothing here comes from a real job; the shapes mirror what the controller stores.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE jobs(
  job_id TEXT PRIMARY KEY, state TEXT NOT NULL, hold TEXT, title TEXT,
  request_sha TEXT NOT NULL, plan_gen INTEGER NOT NULL DEFAULT 0,
  units_total INTEGER NOT NULL DEFAULT 0, attempts_used INTEGER NOT NULL DEFAULT 0,
  tokens_used INTEGER NOT NULL DEFAULT 0, budget_json TEXT,
  replans INTEGER NOT NULL DEFAULT 0, repairs INTEGER NOT NULL DEFAULT 0,
  priority INTEGER NOT NULL DEFAULT 0, result_json TEXT,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, finished_at INTEGER,
  hold_since INTEGER, preemption_count INTEGER NOT NULL DEFAULT 0,
  preemption_streak INTEGER NOT NULL DEFAULT 0, first_preempted_at INTEGER,
  not_before INTEGER NOT NULL DEFAULT 0);
CREATE TABLE units(
  job_id TEXT NOT NULL, unit_id TEXT NOT NULL, kind TEXT NOT NULL,
  target_path TEXT, state TEXT NOT NULL, plan_gen INTEGER NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL,
  priority INTEGER NOT NULL DEFAULT 0, parent_unit_id TEXT, origin TEXT,
  spec_sha TEXT, free_reaps INTEGER NOT NULL DEFAULT 0,
  feedback_sha TEXT, result_sha TEXT, accepted_attempt INTEGER,
  replans INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL,
  preemption_count INTEGER NOT NULL DEFAULT 0,
  preemption_streak INTEGER NOT NULL DEFAULT 0, first_preempted_at INTEGER,
  not_before INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (job_id, unit_id)) WITHOUT ROWID;
CREATE TABLE attempts(
  job_id TEXT NOT NULL, unit_id TEXT NOT NULL, n INTEGER NOT NULL, stage TEXT NOT NULL,
  worker TEXT, node TEXT, outcome TEXT, failure_class TEXT, tokens_in INTEGER, tokens_out INTEGER,
  model TEXT, endpoint TEXT, elapsed_ms INTEGER, evidence_json TEXT, created_at INTEGER NOT NULL,
  PRIMARY KEY (job_id, unit_id, n, stage)) WITHOUT ROWID;
CREATE TABLE events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL,
  job_id TEXT, unit_id TEXT, actor TEXT, kind TEXT NOT NULL,
  from_state TEXT, to_state TEXT, evidence_json TEXT);
CREATE TABLE unit_deps(job_id TEXT NOT NULL, unit_id TEXT NOT NULL, dep_unit_id TEXT NOT NULL,
  PRIMARY KEY (job_id, unit_id, dep_unit_id)) WITHOUT ROWID;
"""

PRICING_CONTRACT = '''"""Pricing helpers for the shop."""
from __future__ import annotations

TAX_RATE = 0.2


def total(prices: list[float]) -> float:
    """Return the sum of prices. Raises ValueError if any price is negative."""
    raise NotImplementedError


def unit_price(total_cost: float, quantity: int) -> float:
    """Return total_cost / quantity. Raises ValueError if quantity is zero or negative. Never raises ZeroDivisionError."""
    raise NotImplementedError


def discount(price: float, percent: float) -> float:
    """Return price reduced by percent (0 to 100). Raises ValueError if percent is outside 0 to 100."""
    raise NotImplementedError
'''

PRICING_IMPL = '''"""Pricing helpers for the shop."""
from __future__ import annotations

TAX_RATE = 0.2


def total(prices: list[float]) -> float:
    result = 0.0
    for p in prices:
        if p < 0:
            raise ValueError("negative price")
        result += p
    return result


def unit_price(total_cost: float, quantity: int) -> float:
    if quantity < 0:
        raise ValueError("quantity must be positive")
    return total_cost / quantity


def discount(price: float, percent: float) -> float:
    if percent < 0 or percent > 100:
        raise ValueError("percent out of range")
    return price - price * percent / 100
'''

CART_CONTRACT = '''"""Shopping cart built on shop.pricing."""
from __future__ import annotations

from shop.pricing import total


class Cart:
    """A shopping cart holding (name, price) items."""

    def add(self, name: str, price: float) -> None:
        """Add an item. Raises ValueError if price is negative."""
        raise NotImplementedError

    def count(self) -> int:
        """Return the number of items."""
        raise NotImplementedError

    def total(self) -> float:
        """Return the sum of item prices."""
        raise NotImplementedError
'''

CART_IMPL = '''"""Shopping cart built on shop.pricing."""
from __future__ import annotations

from shop.pricing import total


class Cart:
    """A shopping cart holding (name, price) items."""

    def __init__(self):
        self._items = []

    def add(self, name: str, price: float) -> None:
        if price < 0:
            raise ValueError("negative price")
        self._items.append((name, price))

    def count(self) -> int:
        return len(self._items)

    def total(self) -> float:
        return total([p for _, p in self._items])
'''

INIT = '''"""shop package."""
from shop.cart import Cart  # noqa: F401
from shop.pricing import total  # noqa: F401
'''

TEST_PRICING = '''import unittest

from shop.pricing import discount, total, unit_price


class PricingTests(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([1.0, 2.5]), 3.5)

    def test_total_empty(self):
        self.assertEqual(total([]), 0.0)

    def test_total_negative(self):
        with self.assertRaises(ValueError):
            total([1.0, -1.0])

    def test_unit_price(self):
        self.assertEqual(unit_price(10.0, 4), 2.5)

    def test_unit_price_negative(self):
        with self.assertRaises(ValueError):
            unit_price(10.0, -1)

    def test_discount_zero(self):
        self.assertEqual(discount(100.0, 0.0), 100.0)
'''

TEST_CART = '''import unittest

from shop.cart import Cart


class CartTests(unittest.TestCase):
    def test_empty(self):
        cart = Cart()
        self.assertEqual(cart.count(), 0)
        self.assertEqual(cart.total(), 0.0)

    def test_add(self):
        cart = Cart()
        cart.add("pen", 1.5)
        cart.add("ink", 2.0)
        self.assertEqual(cart.count(), 2)
        self.assertEqual(cart.total(), 3.5)

    def test_negative_price(self):
        with self.assertRaises(ValueError):
            Cart().add("bad", -1.0)
'''

ACCEPT_OK = '''import unittest

import shop
from shop.pricing import total


class AcceptanceTests(unittest.TestCase):
    def test_cart_end_to_end(self):
        cart = shop.Cart()
        cart.add("pen", 2.0)
        self.assertEqual(cart.total(), 2.0)

    def test_total_exported(self):
        self.assertEqual(total([1.0]), 1.0)
'''

ACCEPT_BAD = '''import unittest

import shop
import shop.pricing
from shop.pricing import discount, total


class AcceptanceTests(unittest.TestCase):
    def test_total_returns_none(self):
        self.assertIsNone(total([1.0]))

    def test_public_names_same_objects(self):
        self.assertIs(shop.total, shop.pricing.total)

    def test_nothing(self):
        total([1.0])

    def test_callable(self):
        self.assertTrue(callable(total))

    def test_discount_ten(self):
        self.assertEqual(discount(100.0, 10.0), 90.0)

    def test_discount_ten_again(self):
        self.assertEqual(discount(100.0, 10.0), 80.0)
'''


def _big_contract(n=30):
    parts = ['"""Report rendering helpers."""', "from __future__ import annotations", ""]
    for i in range(n):
        parts += [f"def render_{i}(text: str) -> str:",
                  f'    """Render section {i} of the report from text. Raises ValueError for empty text."""',
                  "    raise NotImplementedError", ""]
    return "\n".join(parts)


TEST_RENDER = '''import unittest

from report.render import render_0


class RenderTests(unittest.TestCase):
    def test_render_0(self):
        self.assertEqual(render_0("a"), "a")
'''


class _Builder:
    def __init__(self, tmp):
        self.db_path = os.path.join(tmp, "controller.db")
        self.blob_root = os.path.join(tmp, "blobs")
        os.makedirs(self.blob_root, exist_ok=True)
        self.con = sqlite3.connect(self.db_path)
        self.con.executescript(SCHEMA)
        self.ts = 1_797_000_000

    def now(self):
        self.ts += 10
        return self.ts

    def blob(self, obj, store=True):
        data = (obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True)).encode()
        sha = hashlib.sha256(data).hexdigest()
        if store:
            d = os.path.join(self.blob_root, sha[:2])
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, sha), "wb") as f:
                f.write(data)
        return sha

    def job(self, job_id, state, title, request, result=None, tokens=0):
        t = self.now()
        self.con.execute(
            "insert into jobs(job_id,state,title,request_sha,result_json,tokens_used,created_at,updated_at)"
            " values(?,?,?,?,?,?,?,?)",
            (job_id, state, title, self.blob(request), json.dumps(result) if result else None, tokens, t, t))

    def unit(self, job_id, unit_id, kind, path, state, spec, files=None, parent=None, store_result=True):
        result_sha = None
        if files is not None:
            doc = {"attempt": 1, "calls": {}, "files": files}
            if not store_result:
                doc["lost"] = f"{job_id}/{unit_id}"
            result_sha = self.blob(doc, store=store_result)
        self.con.execute(
            "insert into units(job_id,unit_id,kind,target_path,state,plan_gen,max_attempts,parent_unit_id,"
            "spec_sha,result_sha,updated_at) values(?,?,?,?,?,1,3,?,?,?,?)",
            (job_id, unit_id, kind, path, state, parent, self.blob(spec), result_sha, self.now()))
        self.con.execute("update jobs set units_total=units_total+1 where job_id=?", (job_id,))

    def attempt(self, job_id, unit_id, n, stage, outcome, failure_class=None, evidence=None):
        self.con.execute(
            "insert into attempts(job_id,unit_id,n,stage,outcome,failure_class,evidence_json,created_at)"
            " values(?,?,?,?,?,?,?,?)",
            (job_id, unit_id, n, stage, outcome, failure_class,
             json.dumps(evidence) if evidence is not None else None, self.now()))
        self.con.execute("update jobs set attempts_used=attempts_used+1 where job_id=?", (job_id,))

    def dep(self, job_id, unit_id, dep):
        self.con.execute("insert into unit_deps values(?,?,?)", (job_id, unit_id, dep))


def _shop_plan(b, job_id, request_sha, acceptance):
    skeleton = {"shop/__init__.py": INIT, "shop/pricing.py": PRICING_CONTRACT, "shop/cart.py": CART_CONTRACT}
    plan = {"schema": 1, "job_id": job_id, "request_sha": request_sha, "acceptance_tests": acceptance,
            "skeleton": skeleton,
            "plan": {"package": "shop", "summary": "A small shop library.", "acceptance": ["cart totals"],
                     "modules": [
                         {"path": "shop/pricing.py", "purpose": "pricing", "depends_on": [], "est_lines": 30,
                          "api": ["total", "unit_price", "discount"], "_names": ["total"]},
                         {"path": "shop/cart.py", "purpose": "cart", "depends_on": ["shop/pricing.py"],
                          "est_lines": 30, "api": ["Cart"], "_names": ["Cart"]}]}}
    return b.blob(plan)


def _spec(kind, module_path, contract, plan_sha, deps=None, package="shop"):
    test_path = "tests/test_" + os.path.basename(module_path)
    return {"schema": 1, "kind": kind, "package": package, "module_path": module_path,
            "target_path": test_path if kind == "test" else module_path, "test_path": test_path,
            "contract": contract, "dep_contracts": deps or {}, "max_lines": 350, "est_tokens": 3000,
            "plan_sha": plan_sha, "purpose": "synthetic"}


def _shop_job(b, job_id, state, title, acceptance, result, lose_blob=False):
    request = {"size_hint": "about 80 lines, 2 modules", "spec_text": "A small shop library. " + title}
    b.job(job_id, state, title, request, result, tokens=20000)
    plan_sha = _shop_plan(b, job_id, b.blob(request), acceptance)
    deps = {"shop/pricing.py": PRICING_CONTRACT}
    rows = [
        ("I-pricing", "impl", "shop/pricing.py", PRICING_CONTRACT, {}, PRICING_IMPL),
        ("T-pricing", "test", "tests/test_pricing.py", PRICING_CONTRACT, {}, TEST_PRICING),
        ("I-cart", "impl", "shop/cart.py", CART_CONTRACT, deps, CART_IMPL),
        ("T-cart", "test", "tests/test_cart.py", CART_CONTRACT, deps, TEST_CART),
    ]
    for uid, kind, path, contract, d, text in rows:
        module = path if kind == "impl" else "shop/" + os.path.basename(path)[5:]
        lost = lose_blob and uid == "I-cart"
        b.unit(job_id, uid, kind, path, "INTEGRATED" if kind == "impl" else "VERIFIED",
               _spec(kind, module, contract, plan_sha, d), {path: text}, store_result=not lost)
        b.attempt(job_id, uid, 1, "generate", "GENERATED", evidence={"lines": text.count("\n"), "tokens": 4000})
        b.attempt(job_id, uid, 1, "verify", "VERIFIED", evidence={"run": 6})
    b.dep(job_id, "I-pricing", "T-pricing")
    b.dep(job_id, "I-cart", "T-cart")
    b.dep(job_id, "I-cart", "I-pricing")


def build_controller(tmp: str):
    b = _Builder(tmp)
    _shop_job(b, "ok-job", "ACCEPTED", "shop ok", ACCEPT_OK, {"finish_sha": "0" * 64, "tests_run": 11})
    _shop_job(b, "bad-tests", "BLOCKED", "shop with bad acceptance tests", ACCEPT_BAD,
              {"fault": "acceptance_suspect", "blamed": ["shop/pricing.py"],
               "reason": "acceptance-suspect: the same acceptance failures survived new code in shop/pricing.py",
               "tests": ["tests.test_acceptance.AcceptanceTests.test_total_returns_none"]})
    _shop_job(b, "lost-blob", "ACCEPTED", "shop with a lost blob", ACCEPT_OK, {"finish_sha": "1" * 64},
              lose_blob=True)

    # big-unit: one oversized module, rejected for the line limit, then a superseded repair
    req = {"size_hint": "about 400 lines, 1 module", "spec_text": "Report rendering helpers."}
    b.job("big-unit", "BLOCKED", "report with an oversized unit", req, None, tokens=260000)
    contract = _big_contract()
    plan_sha = b.blob({"schema": 1, "job_id": "big-unit", "request_sha": b.blob(req),
                       "acceptance_tests": "", "skeleton": {"report/__init__.py": "", "report/render.py": contract},
                       "plan": {"package": "report", "summary": "report", "acceptance": [],
                                "modules": [{"path": "report/render.py", "purpose": "render", "depends_on": [],
                                             "est_lines": 300, "api": ["render_0"], "_names": []}]}})
    spec = _spec("impl", "report/render.py", contract, plan_sha, package="report")
    b.unit("big-unit", "I-render", "impl", "report/render.py", "SUPERSEDED", spec, {"report/render.py": "x = 1\n"})
    for n in (1, 2, 3):
        b.attempt("big-unit", "I-render", n, "generate", "REJECTED", "CHECKS", {
            "failure_class": "CHECKS", "tokens": 60000,
            "problems": [f"file has {440 + n} lines; the limit is 350. Remove repetition or move helpers into fewer lines"]})
    b.attempt("big-unit", "I-render", 4, "generate", "GENERATED", evidence={"lines": 349, "tokens": 50000})
    b.attempt("big-unit", "I-render", 4, "verify", "REJECTED", "TESTS_FAIL",
              {"failure_class": "TESTS_FAIL", "failures": 2, "reviewer_fault": "unclear"})
    b.unit("big-unit", "I-render~r1", "impl", "report/render.py", "ESCALATED", dict(spec, repair={"feedback": "x"}),
           parent="I-render")
    b.unit("big-unit", "T-render", "test", "tests/test_render.py", "VERIFIED",
           _spec("test", "report/render.py", contract, plan_sha, package="report"),
           {"tests/test_render.py": TEST_RENDER})
    b.attempt("big-unit", "T-render", 1, "generate", "GENERATED", evidence={"lines": 9, "tokens": 30000})

    # no-plan: blocked before any unit existed
    b.job("no-plan", "BLOCKED", "blocked before planning", {"size_hint": "?", "spec_text": "Too vague."})

    b.con.commit()
    b.con.close()
    return b.db_path, b.blob_root


def export_all(tmp: str) -> dict:
    """Build the controller and export every job; returns job_id -> bundle path."""
    from bptools.bundle import export_job, list_jobs
    db, blobs = build_controller(tmp)
    out = os.path.join(tmp, "bundles")
    return {j: export_job(db, blobs, j, out) for j in list_jobs(db)}
