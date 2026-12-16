"""The briefing: what earlier jobs proved, written for the model that plans the next one."""
from __future__ import annotations

MARKER = "--- Notes from earlier jobs (added automatically) ---"
MAX_LESSONS, MAX_PARTS, MAX_PART_CHARS = 6, 2, 3000
MAX_LESSON_CHARS, MAX_BRIEF_CHARS, OWNER_SLOTS = 300, 4500, 2
STRONG_MATCH = 0.5


class BriefError(Exception):
    pass

LESSONS = {
    "expects-none": "Never write a test that expects None from a function whose contract returns a value.",
    "contradiction": "Do not write two tests that expect different results from the same call.",
    "raises-forbidden": "Do not test for an exception the contract says is never raised.",
    "raises-undocumented": "Only test for exceptions the contract documents.",
    "unknown-name": "Tests may use only names the contracts define.",
    "bad-arity": "Call functions in tests with the argument count the contract declares.",
    "no-assert": "Every test must assert something.",
    "identity-on-export/getattr": "Do not assert that getattr(package, name) is a particular object; "
                                  "test behaviour, not object identity.",
    "identity-on-export/direct": "Do not assert that two exported names are the same object; test behaviour.",
    "size-risk": "Keep every module well under the line limit: split a module whose contract lists many "
                 "functions or long docstrings into two before generation.",
    "name-shadow": "Do not give a module the same name as a function or class it exports.",
    "import-cycle": "Modules must not import each other in a cycle.",
    "import-unresolved": "A contract may import only modules that are in the plan or the standard library.",
    "dep-undeclared": "Declare every module a contract imports in its depends_on list.",
    "dep-contract-drift": "A unit must be given the current contract of each module it depends on.",
}


def _lesson(key: str, memory) -> str:
    if key.startswith("learned-rule/"):
        rid = key.split("/", 1)[1]
        return next((r["text"] for r in memory.learned_rules() if r["id"] == rid), "")
    return LESSONS.get(key) or LESSONS.get(key.split("/")[0]) or ""


def _clip(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= MAX_LESSON_CHARS else text[:MAX_LESSON_CHARS - 1].rstrip() + "…"


def all_lessons(memory) -> tuple:
    """(kept, dropped): proven lessons strongest first, with slots reserved for owner-accepted rules."""
    stats, proven, owner, seen = memory.stats(), [], [], set()
    for key in memory.proven():
        text = _clip(_lesson(key, memory))
        if text and text not in seen:
            seen.add(text)
            n = stats[key]["implicated"]
            proven.append((text, f"blocked {n} earlier job{'s' if n != 1 else ''}"))
    for rule in memory.learned_rules():
        text = _clip(rule["text"])
        if text not in seen:
            seen.add(text)
            owner.append((text, "accepted by the owner after a blocked job"))
    keep_owner = owner[:max(OWNER_SLOTS, MAX_LESSONS - len(proven))]
    keep_proven = proven[:MAX_LESSONS - len(keep_owner)]
    kept = keep_proven + keep_owner
    return kept, [x for x in proven + owner if x not in kept]


def lessons(memory) -> list:
    return all_lessons(memory)[0]


def briefing(memory, library=None, request_text: str = "") -> str:
    """'' when there is nothing proven to say."""
    parts = []
    ls = lessons(memory)
    if ls:
        parts.append("Rules learned from earlier jobs on this system:")
        parts += [f"- {text} ({why})" for text, why in ls]
    model = memory.size_model()
    if model.get("n") and "size-risk" in memory.proven():
        est = model["base"] + 8 * model["per_function"] + 24 * model["per_doc_line"]
        parts.append(f"- Measured here: a module with 8 functions and 24 docstring lines comes out near "
                     f"{round(est)} lines. Plan module sizes accordingly.")
    if library is not None and request_text.strip():
        budget, shown = MAX_PART_CHARS, []
        for p in library.relevant(request_text, MAX_PARTS):
            if len(p["contract"]) <= budget:
                budget -= len(p["contract"])
                shown.append(p)
        strong = [p for p in shown if p["score"] >= STRONG_MATCH]
        for group, lead in ((strong, "Modules already built and accepted here that closely match this request. "
                                     "Where one fits, plan the same interface unchanged so the proven code "
                                     "can be reused:"),
                            ([p for p in shown if p not in strong],
                             "Modules built and accepted here that may be relevant; use the interface only "
                             "if it genuinely fits:")):
            block = ["", lead]
            for p in group:
                block += ["", f"# {p['module_path']} (library part {p['key']}, match {p['score']})",
                          p["contract"].rstrip()]
            if group and len("\n".join(parts + block)) <= MAX_BRIEF_CHARS:
                parts += block
    text = "\n".join(parts).strip()
    return text if len(text) <= MAX_BRIEF_CHARS else text[:MAX_BRIEF_CHARS].rsplit("\n", 1)[0]


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def apply_to_request(request: dict, text: str, instrument: str = "unknown") -> dict:
    """A copy of the request with the briefing at the end of spec_text.

    The request's own words are never cut: an earlier briefing is removed only when the
    request carries the record of exactly what was appended and the spec still ends with it.
    The record keeps the hashes an auditor needs: the spec before, the briefing, the instrument."""
    out = dict(request)
    spec = str(out.get("spec_text") or "")
    record = out.get("briefing") if isinstance(out.get("briefing"), dict) else None
    if record and isinstance(record.get("suffix"), str) and record["suffix"] and spec.endswith(record["suffix"]):
        spec = spec[:-len(record["suffix"])]
        if _sha(spec) != record.get("spec_sha256_before"):
            raise BriefError("the request text does not match its briefing record; not modified")
    elif MARKER in spec:
        raise BriefError("spec_text contains the briefing marker but no matching record; not modified "
                         "(remove the old notes by hand, or brief the original request)")
    out.pop("briefing", None)
    if not text:
        out["spec_text"] = spec
        return out
    suffix = f"\n\n{MARKER}\n{text}\n"
    out["spec_text"] = spec + suffix
    out["briefing"] = {"spec_sha256_before": _sha(spec), "text_sha256": _sha(text), "suffix": suffix,
                       "instrument": instrument}
    return out
