import copy
import tempfile
import unittest

from bptools.brief import MARKER, BriefError, all_lessons, apply_to_request, briefing
from bptools.bundle import Bundle, load_bundle
from bptools.gate import plan_gate, test_gate
from bptools.library import Library
from bptools.memory import Memory
from bptools.propose import DecisionError, decide, render_candidates
from tests.fixture import export_all

IDENTITY_TEST = "tests.test_acceptance.AcceptanceTests.test_public_names_same_objects"


class LearningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bundles = {j: load_bundle(p) for j, p in export_all(cls.tmp.name).items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def memory(self, *jobs):
        m = Memory("unused")
        for j in jobs or self.bundles:
            m.learn(self.bundles[j])
        return m

    def identity_block(self, job_id="identity-block"):
        """A job blocked by a test that only a warning-level check noticed."""
        doc = copy.deepcopy(self.bundles["bad-tests"].doc)
        doc["job"]["job_id"] = job_id
        doc["job"]["result"]["tests"] = [IDENTITY_TEST]
        return Bundle(doc)

    # --- briefing ---------------------------------------------------------
    def test_nothing_learned_means_no_briefing(self):
        m = self.memory("ok-job")
        self.assertEqual(briefing(m), "")
        req = {"spec_text": "Build it.", "size_hint": "small"}
        self.assertEqual(apply_to_request(req, ""), req)

    def test_briefing_carries_only_proven_lessons(self):
        text = briefing(self.memory())
        self.assertIn("expects None", text)
        self.assertIn("blocked 1 earlier job", text)
        self.assertIn("line limit", text)
        self.assertNotIn("same object", text)       # fired, never implicated: not a lesson
        self.assertNotIn("assert something", text)

    def test_briefing_offers_relevant_library_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(tmp)
            lib.add(self.bundles["ok-job"])
            m = self.memory()
            text = briefing(m, lib, "A shop cart that computes the total price with a discount")
            self.assertIn("shop/pricing.py", text)
            self.assertIn("def total", text)
            self.assertNotIn("shop/pricing.py", briefing(m, lib, "Parse a binary telemetry stream"))

    def test_briefing_is_appended_once(self):
        req = {"spec_text": "Build it.", "size_hint": "small"}
        once = apply_to_request(req, "- lesson one")
        twice = apply_to_request(once, "- lesson two")
        self.assertEqual(req["spec_text"], "Build it.")
        self.assertEqual(twice["spec_text"].count(MARKER), 1)
        self.assertEqual(apply_to_request(twice, "")["spec_text"], "Build it.")
        self.assertNotIn("briefing", apply_to_request(twice, ""))
        self.assertIn("lesson two", twice["spec_text"])
        self.assertNotIn("lesson one", twice["spec_text"])
        self.assertTrue(twice["spec_text"].startswith("Build it."))

    # --- gates ------------------------------------------------------------
    def test_gates_pass_good_work(self):
        m = self.memory()
        self.assertEqual(plan_gate(self.bundles["ok-job"], m)["verdict"], "pass")
        g = test_gate(self.bundles["ok-job"], m)
        self.assertEqual((g["verdict"], g["action"], g["feedback"]), ("pass", None, {}))

    def test_test_gate_names_the_file_to_repair(self):
        g = test_gate(self.bundles["bad-tests"], self.memory())
        self.assertEqual((g["verdict"], g["action"]), ("fail", "repair-tests"))
        self.assertEqual(list(g["feedback"]), ["tests/test_acceptance.py"])
        self.assertIn("test_total_returns_none", g["feedback"]["tests/test_acceptance.py"])
        self.assertTrue(any("test_nothing" in a for a in g["advisory"]))

    def test_plan_gate_stops_the_oversize_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = plan_gate(self.bundles["big-unit"], self.memory(), Library(tmp))
        self.assertEqual((g["verdict"], g["action"]), ("fail", "replan"))
        self.assertIn("report/render.py", g["feedback"])
        self.assertIn("report/render.py", g["library"])

    def test_gate_stops_raising_a_rule_that_only_fires_on_good_work(self):
        m = self.memory()
        for i in range(4):
            job = dict(m.data["jobs"]["ok-job"], keys={"no-assert": {"count": 1, "implicated": False}}, order=i)
            m.data["jobs"][f"fine{i}"] = job
        g = test_gate(self.bundles["bad-tests"], m)
        self.assertFalse(any("test_nothing" in a for a in g["advisory"]))

    # --- candidates -------------------------------------------------------
    def test_explained_block_makes_no_candidate(self):
        self.assertEqual(self.memory().data["candidates"], {})

    def test_unexplained_failing_test_becomes_a_candidate(self):
        m = self.memory("ok-job")
        m.learn(self.identity_block())
        (cid, cand), = m.data["candidates"].items()
        self.assertEqual((cand["status"], cand["test"]), ("open", IDENTITY_TEST))
        self.assertEqual(cand["fingerprints"], ["assertIs(FUNCTION, FUNCTION)"])
        self.assertIn("assertIs(shop.total", cand["source"])
        self.assertIn("identity-on-export/direct", cand["hints"])
        self.assertIn(cid, render_candidates(m))
        self.assertEqual(m.learned_rules(), [])     # nothing applies until the owner decides

    def test_accepted_candidate_becomes_a_rule_and_a_lesson(self):
        m = self.memory("ok-job")
        m.learn(self.identity_block())
        cid = next(iter(m.data["candidates"]))
        decide(m, cid, "accept", "Do not compare exported functions by identity.")
        g = test_gate(self.bundles["bad-tests"], m)
        hits = [f for f in g["findings"] if f["rule"] == "learned-rule"]
        self.assertEqual([f["where"].rsplit(".", 1)[-1] for f in hits], ["test_public_names_same_objects"])
        self.assertIn("Do not compare exported functions by identity.", briefing(m))
        # the rule now earns its own evidence: a second block it points at promotes it to an error
        m.learn(self.identity_block("identity-block-2"))
        early = test_gate(self.identity_block("next"), m)["feedback"].get("tests/test_acceptance.py", "")
        self.assertNotIn("test_public_names_same_objects", early)          # two blocks are not yet enough
        m.learn(self.identity_block("identity-block-3"))
        m.learn(self.identity_block("identity-block-4"))
        self.assertEqual(m.stats()[f"learned-rule/{cid}"]["implicated"], 3)
        g = test_gate(self.identity_block("next"), m)
        self.assertIn("test_public_names_same_objects", g["feedback"]["tests/test_acceptance.py"])
        self.assertEqual(len(m.data["candidates"]), 1)      # later blocks were explained, no new candidates

    def test_reject_and_bad_decisions(self):
        m = self.memory("ok-job")
        m.learn(self.identity_block())
        cid = next(iter(m.data["candidates"]))
        decide(m, cid, "accept")
        decide(m, cid, "reject")
        self.assertEqual((m.learned_rules(), m.data["candidates"][cid]["status"]), ([], "rejected"))
        with self.assertRaises(DecisionError):
            decide(m, "C-nope", "accept")
        with self.assertRaises(DecisionError):
            decide(m, cid, "maybe")

    def test_pattern_seen_in_accepted_work_cannot_become_a_rule(self):
        m = self.memory("ok-job")
        doc = copy.deepcopy(self.bundles["bad-tests"].doc)
        doc["job"]["job_id"] = "ordinary-failure"
        doc["job"]["result"]["tests"] = ["tests.test_acceptance.AcceptanceTests.test_discount_ten"]
        m.learn(Bundle(doc))
        (cid, cand), = m.data["candidates"].items()
        self.assertEqual(cand["fingerprints"], [])
        with self.assertRaises(DecisionError):
            decide(m, cid, "accept")
        decide(m, cid, "accept", "Check discount arithmetic against the contract.")
        self.assertEqual(m.learned_rules()[0]["fingerprints"], [])

    def test_block_without_failing_tests_is_recorded_as_unexplained(self):
        doc = copy.deepcopy(self.bundles["ok-job"].doc)
        doc["job"].update(job_id="capped", state="BLOCKED",
                          result={"reason": "repair cap reached on shop/cart.py"})
        m = self.memory("ok-job")
        m.learn(Bundle(doc))
        (cand,) = m.data["candidates"].values()
        self.assertEqual((cand["kind"], cand["category"]), ("unexplained-block", "repair_cap"))


    def test_failing_tests_named_only_in_the_reason_are_used(self):
        doc = copy.deepcopy(self.bundles["bad-tests"].doc)
        doc["job"].update(job_id="capped-2", result={
            "reason": "repair cap reached (shop/pricing.py: 5/5); failing: "
                      "['tests.test_acceptance.AcceptanceTests.test_public_names_same_objects', "
                      "'tests.test_acceptance.AcceptanceTests.test_total_returns_none']"})
        m = self.memory("ok-job")
        m.learn(Bundle(doc))
        self.assertTrue(m.data["jobs"]["capped-2"]["keys"]["expects-none"]["implicated"])
        (cand,) = m.data["candidates"].values()      # only the test no blocking check explained
        self.assertTrue(cand["test"].endswith("test_public_names_same_objects"))

    def test_fit_from_small_modules_does_not_hide_a_large_one(self):
        m = self.memory("ok-job")
        for i in range(6):
            m.data["jobs"][f"small{i}"] = dict(m.data["jobs"]["ok-job"])
        self.assertGreaterEqual(m.size_model()["n"], 12)
        g = plan_gate(self.bundles["big-unit"], m)
        self.assertEqual(g["verdict"], "fail")
        self.assertIn("report/render.py", g["feedback"])


    def test_ordinary_failing_tests_share_one_candidate(self):
        doc = copy.deepcopy(self.bundles["bad-tests"].doc)
        doc["job"].update(job_id="many", result={"tests": [
            "tests.test_acceptance.AcceptanceTests.test_discount_ten",
            "tests.test_acceptance.AcceptanceTests.test_callable",
            "tests.test_pricing.PricingTests.test_total",
            "tests.test_pricing.PricingTests.test_unit_price"]})
        m = self.memory("ok-job")
        m.learn(Bundle(doc))
        kinds = sorted(len(c.get("tests") or []) for c in m.data["candidates"].values())
        self.assertEqual(kinds, [0, 3])      # test_callable has its own shape; the other three are grouped
        self.assertIn("3 failing tests", render_candidates(m))


    def test_candidates_merge_once_their_pattern_shows_up_in_accepted_work(self):
        from bptools.memory import learn_bundles
        doc = copy.deepcopy(self.bundles["bad-tests"].doc)
        doc["job"].update(job_id="early", created_at=1, result={"tests": [
            "tests.test_pricing.PricingTests.test_total", "tests.test_pricing.PricingTests.test_unit_price"]})
        m = Memory("unused")
        learn_bundles(m, [Bundle(doc)])              # nothing accepted yet: every shape looks unusual
        self.assertEqual(len(m.data["candidates"]), 2)
        learn_bundles(m, [self.bundles["ok-job"]])   # the same shapes now occur in accepted work
        (cand,) = m.data["candidates"].values()
        self.assertEqual(len(cand["tests"]), 2)


    def test_request_text_is_never_cut(self):
        copied = {"spec_text": f"Part one.\n\n{MARKER}\n- old note\n\nPart two, written by a person.",
                  "size_hint": "s"}
        with self.assertRaises(BriefError):         # marker present, no record: refuse, do not guess
            apply_to_request(copied, "- new")
        once = apply_to_request({"spec_text": "Build it."}, "- lesson", "abc123")
        self.assertEqual(once["briefing"]["instrument"], "abc123")
        self.assertEqual(len(once["briefing"]["spec_sha256_before"]), 64)
        edited = dict(once, spec_text=once["spec_text"] + "One more requirement.")
        with self.assertRaises(BriefError):         # someone wrote after the notes: refuse
            apply_to_request(edited, "- new")

    def test_briefing_has_one_enforced_size_limit(self):
        from bptools.brief import MAX_BRIEF_CHARS, MAX_LESSON_CHARS
        m = self.memory("ok-job")
        m.learn(self.identity_block())
        decide(m, next(iter(m.data["candidates"])), "accept", "x" * 5000)
        text = briefing(m)
        self.assertLessEqual(len(text), MAX_BRIEF_CHARS)
        self.assertLessEqual(max(len(line) for line in text.splitlines()), MAX_LESSON_CHARS + 80)

    def test_owner_accepted_rule_keeps_a_slot(self):
        m = self.memory("ok-job")
        m.learn(self.identity_block())
        decide(m, next(iter(m.data["candidates"])), "accept", "Owner rule.")
        keys = ["expects-none", "contradiction", "raises-forbidden", "unknown-name", "bad-arity", "no-assert",
                "name-shadow", "import-cycle"]
        for i, key in enumerate(keys):      # eight proven lessons compete for six places
            m.data["jobs"][f"p{i}"] = dict(m.data["jobs"]["identity-block"],
                                           keys={key: {"count": 1, "implicated": True}})
        kept, dropped = all_lessons(m)
        self.assertEqual(len(kept), 6)
        self.assertIn("Owner rule.", [t for t, _ in kept])
        self.assertGreaterEqual(len(dropped), 3)
        self.assertNotIn("Owner rule.", [t for t, _ in dropped])


if __name__ == "__main__":
    unittest.main()
