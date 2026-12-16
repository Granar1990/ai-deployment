import os
import tempfile
import unittest

from bptools.bundle import BundleError, export_job, load_bundle
from tests.fixture import build_controller, export_all


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.paths = export_all(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_export_roundtrip(self):
        b = load_bundle(self.paths["ok-job"])
        self.assertEqual(b.job["state"], "ACCEPTED")
        self.assertEqual(sorted(b.files()), ["shop/cart.py", "shop/pricing.py",
                                             "tests/test_cart.py", "tests/test_pricing.py"])
        self.assertIn("tests/test_acceptance.py", b.test_files())
        self.assertIn("shop/__init__.py", b.tree())
        self.assertIn("raise NotImplementedError", b.tree(skeleton_only=True)["shop/cart.py"])
        self.assertNotIn("raise NotImplementedError", b.tree()["shop/cart.py"])

    def test_live_units_skip_superseded(self):
        b = load_bundle(self.paths["big-unit"])
        ids = [u["unit_id"] for u in b.live_units()]
        self.assertEqual(ids, ["I-render~r1", "T-render"])

    def test_missing_blob_recorded_not_raised(self):
        b = load_bundle(self.paths["lost-blob"])
        self.assertEqual(len(b.missing_blobs), 1)
        unit = next(u for u in b.units if u["unit_id"] == "I-cart")
        self.assertIsNone(unit["result"])
        self.assertNotIn("shop/cart.py", b.files())

    def test_no_plan_job_loads(self):
        b = load_bundle(self.paths["no-plan"])
        self.assertEqual(b.units, [])
        self.assertIsNone(b.plan)
        self.assertEqual(b.tree(), {})

    def test_db_opened_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            with open(db, "rb") as f:
                before = f.read()
            os.chmod(db, 0o444)
            export_job(db, blobs, "ok-job", os.path.join(tmp, "out"))
            with open(db, "rb") as f:
                self.assertEqual(f.read(), before)

    def test_unknown_job_and_bad_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            with self.assertRaises(BundleError):
                export_job(db, blobs, "nope", tmp)
            with self.assertRaises(BundleError):
                load_bundle(tmp)


if __name__ == "__main__":
    unittest.main()
