"""Explain one job, or tabulate many: what was planned, what it cost, why it ended as it did."""
from __future__ import annotations

import re

from collections import Counter

from bptools.findings import Finding

TERMINAL = {"ACCEPTED", "BLOCKED", "FAILED", "CANCELLED"}
SIZE_MARK = "lines; the limit"


def _tokens(att) -> int:
    ev = att.get("evidence") if isinstance(att.get("evidence"), dict) else {}
    t = ev.get("tokens")
    if isinstance(t, (int, float)):
        return int(t)
    return int(att.get("tokens_in") or 0) + int(att.get("tokens_out") or 0)


def _event_tokens(bundle) -> dict:
    """unit_id -> tokens recorded on GENERATED transitions (used when attempts carry none)."""
    out = Counter()
    for e in bundle.events:
        ev = e.get("evidence") if isinstance(e.get("evidence"), dict) else {}
        if e.get("to_state") == "GENERATED" and isinstance(ev.get("tokens"), (int, float)):
            out[e.get("unit_id")] += int(ev["tokens"])
    return out


def _is_size_reject(att) -> bool:
    ev = att.get("evidence") if isinstance(att.get("evidence"), dict) else {}
    return (att.get("stage") == "generate" and att.get("outcome") == "REJECTED"
            and any(SIZE_MARK in str(p) for p in ev.get("problems") or []))


def _reviewer_faults(attempts) -> Counter:
    c = Counter()
    for a in attempts:
        ev = a.get("evidence") if isinstance(a.get("evidence"), dict) else {}
        if a.get("stage") == "verify" and a.get("outcome") == "REJECTED":
            c[ev.get("reviewer_fault") or "unrecorded"] += 1
    return c


def _side_from_faults(faults: Counter) -> str:
    total = sum(faults.values())
    if not total:
        return "unknown"
    if faults.get("test", 0) * 2 > total:
        return "test"
    if faults.get("code", 0) * 2 > total:
        return "code"
    return "unknown"


def autopsy(bundle) -> dict:
    job = bundle.job
    state = job.get("state") or "?"
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    reason = str(result.get("reason") or "")
    by_unit = {}
    for a in bundle.attempts:
        by_unit.setdefault(a.get("unit_id"), []).append(a)
    ev_tokens = _event_tokens(bundle)
    states = {u["unit_id"]: u.get("state") for u in bundle.units}

    rejected = [a for a in bundle.attempts if a.get("outcome") == "REJECTED"]
    size_rejects = [a for a in bundle.attempts if _is_size_reject(a)]
    wasted = 0
    timeline = []
    for u in bundle.units:
        atts = by_unit.get(u["unit_id"], [])
        gen_ok = sum(_tokens(a) for a in atts if a.get("stage") == "generate" and a.get("outcome") != "REJECTED")
        if not gen_ok:
            gen_ok = ev_tokens.get(u["unit_id"], 0)
        gen_rej = sum(_tokens(a) for a in atts if a.get("stage") == "generate" and a.get("outcome") == "REJECTED")
        unit_waste = gen_rej + (gen_ok if u.get("state") in ("SUPERSEDED", "ESCALATED") else 0)
        wasted += unit_waste
        timeline.append({
            "unit_id": u["unit_id"], "kind": u.get("kind"), "path": u.get("target_path"),
            "state": u.get("state"), "parent": u.get("parent_unit_id"),
            "tokens": gen_ok + gen_rej, "tokens_wasted": unit_waste,
            "attempts": [{"stage": a.get("stage"), "n": a.get("n"), "outcome": a.get("outcome"),
                          "failure_class": a.get("failure_class")} for a in atts],
            "reviewer_faults": dict(_reviewer_faults(atts)),
        })

    escalated = [u for u in bundle.units if u.get("state") == "ESCALATED"]
    contributing = []
    if len(size_rejects) >= 3:
        contributing.append("size_limit")
    if escalated:
        contributing.append("unit_escalated")
    all_faults = _reviewer_faults(bundle.attempts)
    if all_faults.get("test"):
        contributing.append("tests_blamed_by_reviewer")

    failing = [str(t) for t in result.get("tests") or []]
    if not failing:     # some block reasons carry the failing tests only as text
        failing = list(dict.fromkeys(re.findall(r"\btests\.[A-Za-z_][\w.]*\w", reason)))
    if state == "ACCEPTED":
        category, side = "accepted", "none"
    elif state not in TERMINAL:
        category, side = "in_progress", "none"
    elif not bundle.units:
        category, side = "never_planned", "plan"
    elif result.get("fault") == "acceptance_suspect" or "acceptance-suspect" in reason:
        category, side = "acceptance_suspect", "test"
    elif "no module could be blamed" in reason:
        category = "no_blame"
        side = "test" if "test_acceptance" in reason or any("test_acceptance" in t for t in failing) else "unknown"
    elif "repair cap" in reason:
        category = "repair_cap"
        capped = [p for p in {u.get("target_path") for u in bundle.units} if p and p in reason]
        atts = [a for u in bundle.units if u.get("target_path") in capped for a in by_unit.get(u["unit_id"], [])]
        side = _side_from_faults(_reviewer_faults(atts or bundle.attempts))
        side = "code" if side == "unknown" else side
    elif len(size_rejects) >= 3:
        category, side = "size_limit", "plan"
    elif escalated:
        category = "unit_escalated"
        atts = [a for u in escalated for a in by_unit.get(u["unit_id"], [])]
        side = _side_from_faults(_reviewer_faults(atts))
    else:
        category, side = "other", "unknown"

    findings = []
    jid = bundle.job_id
    if bundle.missing_blobs:
        findings.append(Finding("autopsy", "missing-blobs", "warn", jid,
                                f"{len(bundle.missing_blobs)} blob(s) referenced by the job are not in the store",
                                {"shas": bundle.missing_blobs}))
    if category not in ("accepted", "in_progress"):
        findings.append(Finding("autopsy", f"blocked-{category}", "error", jid,
                                f"fault side: {side}" + (f"; {reason}" if reason else ""),
                                {"contributing": contributing}))
    if size_rejects:
        findings.append(Finding("autopsy", "size-rejections", "warn", jid,
                                f"{len(size_rejects)} generation(s) discarded for the line limit, "
                                f"{sum(_tokens(a) for a in size_rejects)} tokens",
                                {"units": sorted({a.get('unit_id') for a in size_rejects})}))
    tokens_used = int(job.get("tokens_used") or 0) or sum(t["tokens"] for t in timeline)
    return {
        "job_id": jid, "title": job.get("title") or "", "state": state,
        "category": category, "fault_side": side, "reason": reason, "contributing": contributing,
        "failing_tests": failing,
        "size_rejected_paths": sorted({u.get("target_path") for u in bundle.units
                                       if u["unit_id"] in {a.get("unit_id") for a in size_rejects}
                                       and u.get("target_path")}), "units_total": len(bundle.units), "attempts": len(bundle.attempts),
        "rejected": len(rejected), "tokens_used": tokens_used, "tokens_wasted": wasted,
        "timeline": timeline, "findings": findings,
    }


def render(report: dict) -> str:
    r = report
    out = [f"# Autopsy: {r['job_id']}", "",
           f"- Title: {r['title']}",
           f"- State: {r['state']}",
           f"- Outcome category: **{r['category']}** (fault side: {r['fault_side']})"]
    if r["reason"]:
        out.append(f"- Recorded reason: {r['reason']}")
    if r["contributing"]:
        out.append(f"- Contributing: {', '.join(r['contributing'])}")
    if r["failing_tests"]:
        out.append(f"- Failing tests: {', '.join(r['failing_tests'])}")
    pct = f" ({100 * r['tokens_wasted'] // r['tokens_used']}%)" if r["tokens_used"] else ""
    out += [f"- Units: {r['units_total']}; attempts: {r['attempts']}; rejected: {r['rejected']}",
            f"- Tokens: {r['tokens_used']} used, {r['tokens_wasted']} on discarded work{pct}", ""]
    if r["timeline"]:
        out += ["| Unit | Kind | File | State | Attempts | Tokens | Reviewer blamed |", "|---|---|---|---|---|---|---|"]
        for t in r["timeline"]:
            atts = " ".join(f"{a['stage'][:3]}{a['n']}:{(a['failure_class'] or a['outcome'] or '?')}"
                            for a in t["attempts"]) or "-"
            faults = ", ".join(f"{k} {v}" for k, v in sorted(t["reviewer_faults"].items())) or "-"
            out.append(f"| {t['unit_id']} | {t['kind']} | {t['path']} | {t['state']} | {atts} | {t['tokens']} | {faults} |")
        out.append("")
    for f in r["findings"]:
        out.append(f"- **{f.severity}** `{f.rule}`: {f.message}")
    return "\n".join(out).rstrip() + "\n"


def table(reports: list) -> str:
    out = ["| Job | Title | State | Category | Fault side | Units | Rejected | Tokens | Wasted |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in reports:
        out.append(f"| {r['job_id']} | {r['title'][:48]} | {r['state']} | {r['category']} | {r['fault_side']} | "
                   f"{r['units_total']} | {r['rejected']} | {r['tokens_used']} | {r['tokens_wasted']} |")
    cats = Counter(r["category"] for r in reports)
    sides = Counter(r["fault_side"] for r in reports if r["category"] not in ("accepted", "in_progress"))
    used = sum(r["tokens_used"] for r in reports)
    wasted = sum(r["tokens_wasted"] for r in reports)
    out += ["",
            f"Totals: {len(reports)} job(s); " + ", ".join(f"{k} {v}" for k, v in cats.most_common()),
            "Blocked by fault side: " + (", ".join(f"{k} {v}" for k, v in sides.most_common()) or "none"),
            f"Tokens: {used} used, {wasted} on discarded work"]
    return "\n".join(out) + "\n"
