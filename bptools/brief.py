"""The briefing: what earlier jobs proved, written for the model that plans the next one."""
from __future__ import annotations

MARKER = "--- Notes from earlier jobs (added automatically) ---"
MAX_LESSONS, MAX_PARTS, MAX_PART_CHARS = 6, 2, 3000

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


def lessons(memory) -> list:
    """(text, evidence) for proven lessons, then accepted rules not yet proven, strongest first."""
    stats, out, seen = memory.stats(), [], set()
    for key in memory.proven():
        text = _lesson(key, memory)
        if text and text not in seen:
            seen.add(text)
            n = stats[key]["implicated"]
            out.append((text, f"blocked {n} earlier job{'s' if n != 1 else ''}"))
    for rule in memory.learned_rules():
        if rule["text"] not in seen:
            seen.add(rule["text"])
            out.append((rule["text"], "accepted by the owner after a blocked job"))
    return out[:MAX_LESSONS]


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
        if shown:
            parts += ["", "Modules already built and accepted here. Where one fits, plan the same interface "
                          "unchanged so the proven code can be reused:"]
            for p in shown:
                parts += ["", f"# {p['module_path']} (library part {p['key']})", p["contract"].rstrip()]
    return "\n".join(parts).strip()


def apply_to_request(request: dict, text: str) -> dict:
    """A copy of the request with the briefing at the end of spec_text; an old briefing is replaced."""
    out = dict(request)
    spec = str(out.get("spec_text") or "")
    if MARKER in spec:
        spec = spec[:spec.index(MARKER)].rstrip()
    out["spec_text"] = f"{spec}\n\n{MARKER}\n{text}\n" if text else spec
    return out
