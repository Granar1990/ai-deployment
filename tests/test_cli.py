import contextlib
import io
import json
import os
import tempfile
import unittest

from bptools.__main__ import main
from tests.fixture import build_controller


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        db, blobs = build_controller(cls.tmp.name)
        cls.bundles = os.path.join(cls.tmp.name, "b")
        code, out, _ = run("export", "--db", db, "--blobs", blobs, "--all", "--out", cls.bundles)
        assert code == 0 and len(out.split()) == 5

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def b(self, job):
        return os.path.join(self.bundles, job)

    def test_all_writes_reports_and_summary(self):
        out = os.path.join(self.tmp.name, "reports")
        code, _, _ = run("all", self.bundles, "--exec", "--out", out)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(os.listdir(out)), ["SUMMARY.md", "bad-tests.md", "big-unit.md", "lost-blob.md",
                                                   "no-plan.md", "ok-job.md"])
        with open(os.path.join(out, "SUMMARY.md")) as f:
            summary = f.read()
        for word in ("accepted", "acceptance_suspect", "size_limit", "never_planned", "testvet:expects-none",
                     "plancheck:size-risk", "harden:forbidden-exception"):
            self.assertIn(word, summary)
        with open(os.path.join(out, "ok-job.md")) as f:
            ok = f.read()
        self.assertIn("planted bugs", ok)

    def test_exit_codes(self):
        self.assertEqual(run("testvet", self.b("bad-tests"))[0], 1)
        self.assertEqual(run("testvet", self.b("ok-job"))[0], 0)
        self.assertEqual(run("plancheck", self.b("big-unit"))[0], 1)
        self.assertEqual(run("harden", self.b("ok-job"))[0], 0)
        self.assertEqual(run("harden", self.b("ok-job"), "--exec")[0], 1)

    def test_not_a_bundle(self):
        code, out, err = run("autopsy", self.tmp.name + "/nowhere")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_json_and_table(self):
        import json
        code, out, _ = run("testvet", self.b("bad-tests"), "--json")
        self.assertIn("expects-none", [f["rule"] for f in json.loads(out)["bad-tests"]])
        code, out, _ = run("autopsy", self.bundles, "--table")
        self.assertIn("Totals: 5 job(s)", out)
        code, out, _ = run("calibrate", self.bundles)
        self.assertIn("per_function", json.loads(out))


class LearnCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db, self.blobs = build_controller(self.tmp.name)
        self.mem = os.path.join(self.tmp.name, "mem")

    def learn(self):
        return run("learn", "--memory", self.mem, "--db", self.db, "--blobs", self.blobs)

    def test_learn_then_brief_gate_library(self):
        code, out, _ = self.learn()
        self.assertEqual(code, 0)
        self.assertIn("learned 5 new job(s)", out)
        self.assertIn("2 proven lesson(s), 2 library part(s)", out)
        self.assertIn("learned 0 new job(s)", self.learn()[1])
        with open(os.path.join(self.mem, "REPORT.md")) as f:
            report = f.read()
        self.assertIn("| `expects-none` | 1 | 0 | 1 | 1 |", report)
        self.assertIn("Blocked jobs a check pointed at: 2 of 2", report)
        self.assertIn("Written by bptools at commit", report)
        self.assertTrue(os.path.exists(os.path.join(self.mem, "CANDIDATES.md")))

        req = os.path.join(self.tmp.name, "req.json")
        with open(req, "w") as f:
            json.dump({"spec_text": "A shop cart with total price and discount.", "size_hint": "s"}, f)
        code, out, _ = run("brief", "--memory", self.mem, "--request", req)
        doc = json.loads(out)
        self.assertEqual((code, doc["size_hint"]), (0, "s"))
        self.assertIn("expects None", doc["spec_text"])
        self.assertIn("shop/pricing.py", doc["spec_text"])

        b = os.path.join(self.mem, "bundles")
        code, out, _ = run("gate", "tests", os.path.join(b, "bad-tests"), "--memory", self.mem)
        self.assertEqual((code, json.loads(out)["action"]), (0, "repair-tests"))    # verdict is in the JSON
        code, out, _ = run("gate", "plan", os.path.join(b, "ok-job"), "--memory", self.mem)
        verdict = json.loads(out)
        self.assertEqual((code, verdict["verdict"]), (0, "pass"))
        self.assertTrue(all(v["reuse"] for v in verdict["library"].values()))
        code, out, _ = run("library", "examples", os.path.join(b, "bad-tests"), "--memory", self.mem,
                           "--module", "shop/pricing.py")
        self.assertIn("def total", json.loads(out)[0]["code"])

    def test_memory_faults_are_one_line_errors(self):
        os.makedirs(self.mem)
        with open(os.path.join(self.mem, "memory.json"), "w") as f:
            f.write("[]")
        code, _, err = self.learn()
        self.assertEqual((code, err.count("\n")), (2, 1))
        code, _, err = run("decide", "--memory", os.path.join(self.tmp.name, "empty"), "C-nope", "accept")
        self.assertEqual(code, 2)
        self.assertIn("no candidate", err)
        self.assertEqual(run("brief", "--memory", os.path.join(self.tmp.name, "empty"))[1].strip(), "")


class CrashTests(unittest.TestCase):
    def test_a_crash_is_not_a_verdict(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = build_controller(tmp)
            mem = os.path.join(tmp, "mem")
            run("learn", "--memory", mem, "--db", db, "--blobs", blobs)
            bundle = os.path.join(mem, "bundles", "ok-job")
            with mock.patch("bptools.__main__.test_gate", side_effect=KeyError("boom")):
                code, out, err = run("gate", "tests", bundle, "--memory", mem)
            self.assertEqual((code, out), (3, ""))
            self.assertIn("internal error, no result", err)
            self.assertEqual(err.count("\n"), 1)


if __name__ == "__main__":
    unittest.main()
