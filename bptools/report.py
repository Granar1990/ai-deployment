"""REPORT.md: what the memory holds and whether the pipeline is getting better."""
from __future__ import annotations

from bptools.brief import all_lessons
from bptools.findings import instrument_id


def _pct(x) -> str:
    return "n/a" if x is None else f"{round(100 * x)}%"


def render_report(memory, library=None) -> str:
    t, stats = memory.trend(), memory.stats()
    kept, dropped = all_lessons(memory)
    out = ["# What the pipeline has learned", "",
           f"Written by bptools at commit {instrument_id()} (cloud-authored, instrument only, not part of the "
           "pipeline's deliverables).", "",
           f"- Finished jobs learned: {t['jobs']} ({t['accepted']} accepted, {t['blocked']} blocked)"
           + (f"; {t['synthetic_jobs_ignored']} jobs that used no model tokens are ignored"
              if t["synthetic_jobs_ignored"] else ""),
           f"- Pass rate: {_pct(t['pass_rate'])} overall; first half {_pct(t['pass_rate_first_half'])}, "
           f"second half {_pct(t['pass_rate_second_half'])}, last five {_pct(t['pass_rate_last_5'])}",
           f"- Tokens: {t['tokens_used']} used, {t['tokens_wasted']} on discarded work "
           f"({_pct(t['wasted_share'])})",
           f"- Blocked jobs a check pointed at: {t['blocked_explained']} of {t['blocked']} "
           f"({t['tokens_on_explained_blocks']} tokens were spent on those jobs, "
           f"{t['largest_explained_job_tokens']} of them on a single job)"]
    if library is not None:
        out.append(f"- Library: {len(library.parts())} proven parts")
    opened = sum(c["status"] == "open" for c in memory.data["candidates"].values())
    out += [f"- Rule candidates awaiting a decision: {opened} (see CANDIDATES.md)", "",
            "## Lessons in the briefing", ""]
    out += [f"- {text} ({why})" for text, why in kept] or ["None yet: no check has been tied to a block."]
    if dropped:
        out += ["", f"Left out for lack of room ({len(dropped)}):"] + [f"- {text} ({why})" for text, why in dropped]
    if library is not None:
        alt = sum(len(p.get("alternates") or []) for p in library.parts())
        if alt:
            out += ["", f"Library: {alt} later accepted implementation(s) differed from the stored one "
                        "for the same contract; the first is kept."]
    out += ["", "## Evidence per check", "",
            "| Check | Jobs fired | Accepted | Blocked | Pointed at the block | Effect |", "|---|---|---|---|---|---|"]
    for key in sorted(stats, key=lambda k: (-stats[k]["implicated"], -stats[k]["fired"], k)):
        st = stats[key]
        effect = {("warn", "info"): "silenced as noise", ("warn", "error"): "raised to blocking"}.get(
            ("warn", memory.effective_severity(key, "warn", stats)), "")
        if not effect and memory.effective_severity(key, "error", stats) == "info":
            effect = "silenced as noise"
        out.append(f"| `{key}` | {st['fired']} | {st['accepted']} | {st['blocked']} | {st['implicated']} | {effect} |")
    out += ["", "## Blocked jobs", "", "| Job | Title | How it ended | Tokens | Pointed at by |", "|---|---|---|---|---|"]
    for j in memory.real_jobs():
        if j["category"] != "accepted":
            hit = ", ".join(sorted(k for k, v in j["keys"].items() if v.get("implicated"))) or "nothing (unexplained)"
            out.append(f"| {j['job_id']} | {j['title'] or ''} | {j['category']} | {j['tokens_used']} | {hit} |")
    m = memory.size_model()
    out += ["", "## Size model", "",
            (f"Fitted on {m['n']} generated modules: {m['base']:.1f} lines + {m['per_function']:.1f} per function + "
             f"{m['per_class']:.1f} per class + {m['per_doc_line']:.2f} per docstring line."
             if m.get("n") else "Too few samples yet; using the built-in default.")]
    return "\n".join(out) + "\n"
