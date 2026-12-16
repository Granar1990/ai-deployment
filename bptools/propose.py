"""Rule candidates: blocks that no existing check explains, put to the owner for a decision.

Nothing here becomes a rule by itself. A candidate is evidence plus a suggested pattern;
`decide` records the owner's verdict, and only accepted candidates are applied.
"""
from __future__ import annotations

import ast
import hashlib

from bptools import autopsy as ap
from bptools.contracts import parse_all
from bptools.findings import finding_key
from bptools.testvet import assert_fingerprints, testvet

MAX_PER_JOB = 5
SKIP = ("accepted", "in_progress", "never_planned")


class DecisionError(Exception):
    pass


def _method(test_id: str) -> str:
    return test_id.rsplit(".", 1)[-1]


def _test_source(text: str, method: str) -> str:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return ""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == method:
            return (ast.get_source_segment(text, node) or "")[:1500]
    return ""


def _cid(job_id: str, what: str) -> str:
    return "C-" + hashlib.sha256(f"{job_id}\n{what}".encode()).hexdigest()[:8]


def propose(memory, bundle) -> list:
    """Candidates for one blocked job; stored in the memory (existing decisions are kept)."""
    report = ap.autopsy(bundle)
    if report["category"] in SKIP or (report["category"] != "in_progress" and not report["tokens_used"]):
        return []
    findings = memory.effective(testvet(bundle, memory.learned_rules()))
    # explained = a blocking check names the test, or a rule the owner already accepted matches it
    explained = {_method(f.where.rsplit("::", 1)[-1]) for f in findings
                 if "::" in f.where and (f.severity == "error" or f.rule == "learned-rule")}
    apis, _ = parse_all(bundle.contracts())
    tests = bundle.test_files()
    seen_ok = memory.accepted_fingerprints()
    out, ordinary = [], []
    for test_id in report["failing_tests"]:
        method = _method(test_id)
        if method in explained:
            continue
        cand = {"job_id": bundle.job_id, "kind": "failing-test", "test": test_id, "reason": report["reason"][:600],
                "path": None, "source": "", "fingerprints": [], "hints": [], "status": "open", "text": None}
        for path, text in tests.items():
            fps = {w: f for w, f in assert_fingerprints(text, path, apis).items() if _method(w) == method}
            if fps:
                cand["path"] = path
                cand["source"] = _test_source(text, method)
                cand["fingerprints"] = sorted({fp for f in fps.values() for fp in f if fp not in seen_ok})
                break
        cand["hints"] = sorted({finding_key(f) for f in findings
                                if f.severity == "warn" and _method(f.where.rsplit("::", 1)[-1]) == method})
        (out if cand["fingerprints"] else ordinary).append((_cid(bundle.job_id, test_id), cand))
    out = out[:MAX_PER_JOB]
    if ordinary:
        # tests that look like ordinary ones: one entry for the job, not one per test
        first = ordinary[0][1]
        first["tests"] = [c["test"] for _, c in ordinary]
        first["hints"] = sorted({h for _, c in ordinary for h in c["hints"]})
        out.append((_cid(bundle.job_id, "ordinary"), first))
    key_facts = (memory.data["jobs"].get(bundle.job_id) or {}).get("keys") or {}
    if not report["failing_tests"] and not any(k.get("implicated") for k in key_facts.values()):
        out.append((_cid(bundle.job_id, report["category"]), {
            "job_id": bundle.job_id, "kind": "unexplained-block", "test": None, "reason": report["reason"][:600],
            "path": None, "source": "", "fingerprints": [], "hints": sorted(key_facts), "status": "open",
            "text": None, "category": report["category"]}))
    for cid, cand in out:
        memory.data["candidates"].setdefault(cid, cand)
    return [cid for cid, _ in out]


def live_fingerprints(memory, cand: dict) -> list:
    """A candidate's fingerprints that still never occur in accepted jobs."""
    seen_ok = memory.accepted_fingerprints()
    return [fp for fp in cand.get("fingerprints") or [] if fp not in seen_ok]


def consolidate(memory) -> None:
    """Merge a job's open candidates whose patterns have since turned up in accepted jobs into one entry."""
    cands, by_job = memory.data["candidates"], {}
    for cid in sorted(cands):
        c = cands[cid]
        if c["status"] == "open" and c["kind"] == "failing-test" and not live_fingerprints(memory, c):
            by_job.setdefault(c["job_id"], []).append(cid)
    for cids in by_job.values():
        keep = cands[cids[0]]
        tests = list(keep.get("tests") or [keep["test"]])
        for cid in cids[1:]:
            other = cands.pop(cid)
            tests += [t for t in (other.get("tests") or [other["test"]]) if t not in tests]
            keep["hints"] = sorted(set(keep["hints"]) | set(other["hints"]))
        keep["fingerprints"] = []
        if len(tests) > 1:
            keep["tests"] = tests


def decide(memory, cid: str, verdict: str, text: str | None = None) -> dict:
    cand = memory.data["candidates"].get(cid)
    if cand is None:
        raise DecisionError(f"no candidate {cid}")
    if verdict not in ("accept", "reject"):
        raise DecisionError("verdict must be accept or reject")
    memory.data["learned_rules"] = [r for r in memory.data["learned_rules"] if r["id"] != cid]
    if verdict == "reject":
        cand["status"] = "rejected"
        return cand
    fps = live_fingerprints(memory, cand)
    if not fps and not text:
        raise DecisionError(f"{cid} has no pattern that is absent from accepted jobs; "
                            "accept it with --text to keep it as a briefing lesson only")
    cand["status"], cand["text"] = "accepted", text or f"tests must not assert {' or '.join(fps)}"
    memory.data["learned_rules"].append({"id": cid, "fingerprints": fps, "text": cand["text"],
                                         "job_id": cand["job_id"]})
    return cand


def render_candidates(memory) -> str:
    cands = memory.data["candidates"]
    out = ["# Rule candidates", "",
           "Blocks that no existing check explained. Nothing here is applied until accepted:",
           "`python3 -m bptools decide --memory DIR <ID> accept|reject [--text \"lesson\"]`", ""]
    order = {"open": 0, "accepted": 1, "rejected": 2}
    for cid, c in sorted(cands.items(), key=lambda kv: (order.get(kv[1]["status"], 3), kv[0])):
        out.append(f"## {cid} — {c['status']} — job {c['job_id']}")
        out.append(f"- Kind: {c['kind']}" + (f" ({c['category']})" if c.get("category") else ""))
        if len(c.get("tests") or []) > 1:
            out.append(f"- {len(c['tests'])} failing tests, none with an unusual shape, e.g. `{c['test']}`")
        elif c.get("test"):
            out.append(f"- Failing test: `{c['test']}`")
        if c.get("reason"):
            out.append(f"- Recorded reason: {c['reason']}")
        fps = live_fingerprints(memory, c)
        if fps:
            out.append("- Pattern never seen in an accepted job: " + ", ".join(f"`{f}`" for f in fps))
        elif c["kind"] == "failing-test":
            out.append("- No distinctive pattern: every assertion shape here also occurs in accepted jobs, "
                       "so the fault is more likely in the code or the contract than in the form of the test.")
        if c.get("hints"):
            out.append("- Checks that fired here without settling it: " + ", ".join(c["hints"]))
        if c.get("text"):
            out.append(f"- Lesson: {c['text']}")
        if c.get("source"):
            out += ["", "```python", c["source"], "```"]
        out.append("")
    if not cands:
        out.append("None so far.")
    return "\n".join(out) + "\n"
