"""Gates: a verdict on a plan or a test set, plus the feedback to send back to the model."""
from __future__ import annotations

from bptools.findings import to_json
from bptools.plancheck import plancheck
from bptools.testvet import testvet


def _verdict(gate, action, findings, split) -> dict:
    errors = [f for f in findings if f.severity == "error"]
    warns = [f for f in findings if f.severity == "warn"]
    units = {}
    for f in errors:
        units.setdefault(split(f.where), []).append(f)
    feedback = {}
    for unit, fs in sorted(units.items()):
        lines = [f"- {f.where.split('::', 1)[-1] if '::' in f.where else f.where}: {f.message}" for f in fs]
        feedback[unit] = "These problems were found before any code was run. Fix each one:\n" + "\n".join(lines)
    return {"gate": gate, "verdict": "fail" if errors else "pass", "action": action if errors else None,
            "feedback": feedback, "advisory": [f"{f.where}: {f.message}" for f in warns],
            "findings": to_json(errors + warns)}


def plan_gate(bundle, memory, library=None) -> dict:
    """Check a plan before any unit is generated. Fail means: send the feedback to the planner and replan."""
    findings = memory.effective(plancheck(bundle, memory.size_model()))
    out = _verdict("plan", "replan", findings, lambda where: where.split("::", 1)[0])
    if library is not None:
        out["library"] = library.match(bundle)
    return out


def test_gate(bundle, memory) -> dict:
    """Check tests before they are used to judge code. Fail means: repair the named test files, not the code."""
    findings = memory.effective(testvet(bundle, memory.learned_rules()))
    return _verdict("tests", "repair-tests", findings, lambda where: where.split("::", 1)[0])
