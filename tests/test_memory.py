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
        for i in range(2):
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
        self.assertEqual((t["jobs"], t["accepted"], t["blocked"], t["blocked_explained"]), (5, 2, 3, 2))
        self.assertEqual(t["tokens_on_explained_blocks"], 20000 + 260000)
        self.assertEqual(m.size_model()["n"], 0)     # 8 samples: too few to trust a fit
        for i in range(2):
            m.data["jobs"][f"more{i}"] = dict(m.data["jobs"]["ok-job"])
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


if __name__ == "__main__":
    unittest.main()
