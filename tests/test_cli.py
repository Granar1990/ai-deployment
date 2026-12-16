import contextlib
import io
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


if __name__ == "__main__":
    unittest.main()
