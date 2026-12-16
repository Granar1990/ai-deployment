import copy
import os
import tempfile
import unittest

from bptools.bundle import Bundle, load_bundle
from bptools.findings import Finding
from bptools.memory import Memory, MemoryFault, learn_from_controller
from tests.fixture import build_controller, export_all


def fake_job(category, keys, tokens=1000, order=0):
    return {"title": "t", "state": "ACCEPTED" if category == "accepted" else "BLOCKED", "category": category,
            "fault_side": "none", "reason": "", "failing_tests": [], "tokens_used": tokens, "tokens_wasted": 0,
            "order": order, "synthetic": False, "keys": keys, "size_samples": [], "fingerprints": []}


class MemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def learned(self):
        m = Memory(os.path.join(self.tmp.name, "unused"))
        for b in self.bundles.values():
            m.learn(b)
        return m

    def test_evidence_links_findings_to_real_blocks(self):
        st = self.learned().stats()
        self.assertEqual(st["expects-none"], {"fired": 1, "accepted": 0, "blocked": 1, "implicated": 1})
        self.assertEqual(st["size-risk"]["implicated"], 1)
        self.assertEqual(st["identity-on-export/direct"]["implicated"], 0)
        self.assertEqual(self.learned().proven(), ["expects-none", "size-risk"])

    def test_learn_is_idempotent(self):
        m = self.learned()
        before = copy.deepcopy(m.data)
        self.assertFalse(m.learn(self.bundles["bad-tests"]))
        self.assertEqual(m.data, before)

    def test_in_progress_jobs_wait(self):
        doc = copy.deepcopy(self.bundles["bad-tests"].doc)
        doc["job"]["state"] = "RUNNING"
        m = Memory("x")
        self.assertFalse(m.learn(Bundle(doc)))
        self.assertFalse(m.is_learned("bad-tests"))
        self.assertTrue(m.learn(self.bundles["bad-tests"]))

    def test_empty_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = Memory.load(os.path.join(tmp, "nothing-here"))
            self.assertEqual((m.stats(), m.proven(), m.trend()["jobs"]), ({}, [], 0))
            self.assertEqual(m.size_model()["n"], 0)
            f = Finding("testvet", "expects-none", "error", "a::T.test_x", "m")
            self.assertEqual(m.effective([f])[0].severity, "error")

    def test_corrupt_memory_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "memory.json")
            with open(path, "w") as f:
                f.write("{not json")
            with self.assertRaises(MemoryFault):
                Memory.load(tmp)
            with open(path) as f:
                self.assertEqual(f.read(), "{not json")

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            m = self.learned()
            m.dir = tmp
            m.save()
            self.assertEqual(Memory.load(tmp).stats(), m.stats())

    def test_noisy_rule_is_demoted_and_proven_rule_promoted(self):
        m = Memory("x")
        for i in range(4):
            m.data["jobs"][f"a{i}"] = fake_job("accepted", {"noisy": {"count": 2, "implicated": False}}, order=i)
        for i in range(3):
            m.data["jobs"][f"b{i}"] = fake_job("no_blame", {"sharp": {"count": 1, "implicated": True}}, order=9 + i)
        self.assertEqual(m.effective_severity("noisy", "warn"), "info")
        self.assertEqual(m.effective_severity("sharp", "warn"), "error")
        self.assertEqual(m.effective_severity("unseen", "warn"), "warn")
        m.data["jobs"]["b9"] = fake_job("no_blame", {"noisy": {"count": 1, "implicated": True}}, order=20)
        self.assertEqual(m.effective_severity("noisy", "warn"), "warn")   # one real block stops the demotion

    def test_synthetic_jobs_are_ignored(self):
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        doc["job"]["tokens_used"] = 0
        doc["attempts"], doc["events"] = [], []
        doc["job"]["job_id"] = "fixture-like"
        m = Memory("x")
        m.learn(Bundle(doc))
        self.assertEqual((m.trend()["jobs"], m.trend()["synthetic_jobs_ignored"]), (0, 1))

    def test_trend_and_size_model(self):
        m = self.learned()
        t = m.trend()
        self.assertEqual((t["jobs"], t["accepted"], t["blocked"], t["blocked_explained"]), (4, 2, 2, 2))      # the zero-token job is not counted
        self.assertEqual(t["tokens_on_explained_blocks"], 20000 + 260000)
        self.assertEqual(m.size_model()["n"], 0)     # 8 samples: too few to trust a fit
        for i in range(2):
            m.data["jobs"][f"more{i}"] = dict(m.data["jobs"]["ok-job"])
        self.assertEqual(m.trend()["largest_explained_job_tokens"], 260000)
        self.assertEqual(m.size_model()["n"], 12)    # includes the three rejected oversize generations
        self.assertTrue(m.accepted_fingerprints())

    def test_learn_from_controller(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            m = Memory.load(os.path.join(tmp, "mem"))
            self.assertEqual(len(learn_from_controller(m, db, blobs)), 5)
            self.assertEqual(learn_from_controller(m, db, blobs), [])
            self.assertTrue(os.path.isdir(os.path.join(tmp, "mem", "bundles", "ok-job")))


    def test_running_jobs_are_not_exported(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            con = sqlite3.connect(db)
            con.execute("update jobs set state='RUNNING' where job_id='ok-job'")
            con.commit()
            con.close()
            m = Memory.load(os.path.join(tmp, "mem"))
            self.assertEqual(len(learn_from_controller(m, db, blobs)), 4)
            self.assertFalse(os.path.exists(os.path.join(tmp, "mem", "bundles", "ok-job")))


    def test_check_that_fires_on_blocks_without_explaining_them_is_silenced(self):
        m = Memory("x")
        for i in range(3):
            m.data["jobs"][f"a{i}"] = fake_job("accepted", {"vague": {"count": 1, "implicated": False}}, order=i)
        for i in range(3):
            m.data["jobs"][f"b{i}"] = fake_job("no_blame", {"vague": {"count": 1, "implicated": False}}, order=5 + i)
        self.assertEqual(m.effective_severity("vague", "warn"), "info")     # 50% blocked, same as the base rate
        for i in range(6):
            m.data["jobs"][f"c{i}"] = fake_job("accepted", {}, order=20 + i)
        self.assertEqual(m.effective_severity("vague", "warn"), "warn")     # now it does separate: keep it

    def test_plan_finding_is_tied_to_a_block_that_names_its_module(self):
        from bptools.memory import implicated
        f = Finding("plancheck", "import-cycle", "error", "shop/cart.py", "m")
        blocked = {"category": "other", "reason": "replan cap reached: shop/cart.py could not be planned"}
        self.assertTrue(implicated(f, blocked))
        self.assertFalse(implicated(f, dict(blocked, reason="replan cap reached: shop/pricing.py")))
        self.assertFalse(implicated(f, dict(blocked, category="accepted")))

    def test_old_bundles_are_pruned_but_facts_stay(self):
        from bptools.memory import prune_bundles
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            m = Memory.load(os.path.join(tmp, "mem"))
            learn_from_controller(m, db, blobs)
            gone = prune_bundles(m, keep=2)
            self.assertEqual(len(gone), 3)
            self.assertEqual(len(os.listdir(os.path.join(tmp, "mem", "bundles"))), 2)
            self.assertEqual(len(m.data["jobs"]), 5)


    def test_live_controller_files_are_not_touched(self):
        import hashlib
        import sqlite3

        def state(db):
            out = {}
            for p in (db, db + "-wal", db + "-shm"):
                with open(p, "rb") as f:
                    out[p] = (hashlib.sha256(f.read()).hexdigest(), os.stat(p).st_mtime_ns)
            return out

        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            writer = sqlite3.connect(db)            # a live controller: write-ahead log, connection held open
            try:
                writer.execute("pragma journal_mode=wal")
                writer.execute("update jobs set title = title")
                writer.commit()
                before = state(db)
                m = Memory.load(os.path.join(tmp, "mem"))
                self.assertEqual(len(learn_from_controller(m, db, blobs)), 5)
                self.assertEqual(state(db), before)
            finally:
                writer.close()


if __name__ == "__main__":
    unittest.main()
