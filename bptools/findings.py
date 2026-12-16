"""Finding record shared by every tool, plus Markdown/JSON rendering."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

SEVERITIES = ("error", "warn", "info")


@dataclass
class Finding:
    tool: str
    rule: str
    severity: str
    where: str
    message: str
    data: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.severity not in SEVERITIES:
            raise ValueError(f"bad severity {self.severity!r}")


def to_json(findings) -> list:
    return [asdict(f) for f in findings]


def has_errors(findings) -> bool:
    return any(f.severity == "error" for f in findings)


def render_markdown(title: str, findings, extra: str = "") -> str:
    out = [f"## {title}", ""]
    if extra:
        out += [extra.rstrip(), ""]
    counts = {s: sum(1 for f in findings if f.severity == s) for s in SEVERITIES}
    out.append(f"{counts['error']} error(s), {counts['warn']} warning(s), {counts['info']} note(s)")
    out.append("")
    order = {s: i for i, s in enumerate(SEVERITIES)}
    for f in sorted(findings, key=lambda f: (order[f.severity], f.rule, f.where)):
        out.append(f"- **{f.severity}** `{f.rule}` {f.where}: {f.message}")
    return "\n".join(out).rstrip() + "\n"
