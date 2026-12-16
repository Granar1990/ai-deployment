import tempfile
import unittest

from bptools.autopsy import autopsy, render, table
from bptools.bundle import load_bundle
from tests.fixture import export_all


class AutopsyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.reports = {j: autopsy(load_bundle(p)) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def check(self, job, category, side):
        r = self.reports[job]
        self.assertEqual((r["category"], r["fault_side"]), (category, side))

    def test_accepted(self):
        self.check("ok-job", "accepted", "none")
        self.assertEqual(self.reports["ok-job"]["tokens_wasted"], 0)

    def test_acceptance_suspect(self):
        self.check("bad-tests", "acceptance_suspect", "test")

    def test_size_limit(self):
        self.check("big-unit", "size_limit", "plan")
        self.assertIn("unit_escalated", self.reports["big-unit"]["contributing"])

    def test_never_planned(self):
        self.check("no-plan", "never_planned", "plan")

    def test_superseded_attempts_count_as_waste(self):
        self.assertEqual(self.reports["big-unit"]["tokens_wasted"], 3 * 60000 + 50000)

    def test_missing_blob_is_a_finding(self):
        rules = [f.rule for f in self.reports["lost-blob"]["findings"]]
        self.assertIn("missing-blobs", rules)

    def test_no_blame_and_repair_cap_reasons(self):
        from bptools.bundle import Bundle
        base = {"job": {"job_id": "x", "state": "BLOCKED"},
                "units": [{"unit_id": "I-a", "kind": "impl", "target_path": "p/a.py", "state": "ESCALATED"}]}
        b = Bundle(dict(base, job=dict(base["job"], result={
            "reason": "1 whole-program tests fail and no module could be blamed: "
                      "['tests.test_acceptance.T.test_x']"})))
        r = autopsy(b)
        self.assertEqual((r["category"], r["fault_side"]), ("no_blame", "test"))
        b = Bundle(dict(base, job=dict(base["job"], result={"reason": "repair cap reached (p/a.py: 5/5)"}),
                        attempts=[{"unit_id": "I-a", "stage": "verify", "outcome": "REJECTED", "n": i,
                                   "evidence": {"reviewer_fault": "test"}} for i in range(3)]))
        r = autopsy(b)
        self.assertEqual((r["category"], r["fault_side"]), ("repair_cap", "test"))

    def test_render_and_table(self):
        text = render(self.reports["big-unit"])
        self.assertIn("size_limit", text)
        self.assertIn("I-render~r1", text)
        t = table(list(self.reports.values()))
        self.assertEqual(sum(1 for line in t.splitlines() if line.startswith("| ") and "Job" not in line
                             and "---" not in line), len(self.reports))
        self.assertIn("Totals: 5 job(s)", t)


if __name__ == "__main__":
    unittest.main()
