"""Command line: python3 -m bptools <command> ..."""
from __future__ import annotations

import argparse
import json
import os
import sys
import warnings
from collections import Counter

from bptools import autopsy as ap
from bptools.bundle import BundleError, expand, export_job, list_jobs, load_bundle, snapshot
from bptools.dynvet import mutation_run, skeleton_run
from bptools.findings import has_errors, instrument_id, render_markdown, to_json
from bptools.harden import harden_fuzz, harden_static
from bptools.plancheck import calibrate, plancheck
from bptools.brief import BriefError, apply_to_request, briefing
from bptools.gate import plan_gate, test_gate
from bptools.library import Library
from bptools.memory import Memory, MemoryFault, learn_bundles, learn_from_controller
from bptools.propose import DecisionError, decide, render_candidates
from bptools.report import render_report
from bptools.testvet import testvet


def _bundles(args):
    return [load_bundle(p) for p in expand(args.bundles)]


def _emit(args, per_job: dict, title: str) -> int:
    """per_job: job_id -> findings. Prints Markdown or JSON; returns the exit code."""
    if args.json:
        print(json.dumps({j: to_json(fs) for j, fs in per_job.items()}, indent=1))
    else:
        for j, fs in per_job.items():
            print(render_markdown(f"{title}: {j}", fs))
    return 1 if any(has_errors(fs) for fs in per_job.values()) else 0


def cmd_export(args) -> int:
    with snapshot(args.db) as db:
        jobs = list_jobs(db) if args.all else [args.job]
        for j in jobs:
            print(export_job(db, args.blobs, j, args.out))
    return 0


def cmd_autopsy(args) -> int:
    reports = [ap.autopsy(b) for b in _bundles(args)]
    if args.json:
        print(json.dumps([dict(r, findings=to_json(r["findings"])) for r in reports], indent=1))
    elif args.table:
        print(ap.table(reports))
    else:
        print("\n".join(ap.render(r) for r in reports))
    return 0


def _model(args):
    if getattr(args, "model", None):
        with open(args.model) as f:
            return json.load(f)
    return None


def cmd_plancheck(args) -> int:
    model = _model(args)
    return _emit(args, {b.job_id: plancheck(b, model) for b in _bundles(args)}, "Plan check")


def cmd_calibrate(args) -> int:
    print(json.dumps(calibrate(_bundles(args)), indent=1))
    return 0


def _testvet(b, do_exec, do_mutate):
    fs = testvet(b)
    if do_exec:
        fs += skeleton_run(b)
    if do_mutate:
        fs += mutation_run(b)[1]
    return fs


def cmd_testvet(args) -> int:
    return _emit(args, {b.job_id: _testvet(b, args.exec, args.mutate) for b in _bundles(args)}, "Test vetting")


def _harden(b, do_exec):
    fs = harden_static(b)
    if do_exec:
        fs += harden_fuzz(b)
    return fs


def cmd_harden(args) -> int:
    return _emit(args, {b.job_id: _harden(b, args.exec) for b in _bundles(args)}, "Hardening")


def cmd_all(args) -> int:
    os.makedirs(args.out, exist_ok=True)
    model = _model(args)
    reports, rule_counts = [], Counter()
    for b in _bundles(args):
        report = ap.autopsy(b)
        reports.append(report)
        accepted = report["category"] == "accepted"
        sections = [
            ("Plan check", plancheck(b, model)),
            ("Test vetting", _testvet(b, args.exec, args.exec and accepted)),
            ("Hardening", _harden(b, args.exec and accepted) if b.files() else []),
        ]
        text = ap.render(report)
        for title, fs in sections:
            text += "\n" + render_markdown(title, fs)
            rule_counts.update(f"{f.tool}:{f.rule}" for f in fs if f.severity != "info")
        with open(os.path.join(args.out, f"{b.job_id}.md"), "w", encoding="utf-8") as f:
            f.write(text)
    summary = "# bptools summary\n\n" + ap.table(reports) + "\n## Findings across all jobs\n\n"
    summary += "\n".join(f"- `{rule}`: {n}" for rule, n in rule_counts.most_common()) or "none"
    with open(os.path.join(args.out, "SUMMARY.md"), "w", encoding="utf-8") as f:
        f.write(summary + "\n")
    print(os.path.join(args.out, "SUMMARY.md"))
    return 0


def _open(args):
    return Memory.load(args.memory), Library(os.path.join(args.memory, "library"))


def _write_reports(memory, library) -> None:
    for name, text in (("REPORT.md", render_report(memory, library)), ("CANDIDATES.md", render_candidates(memory))):
        with open(os.path.join(memory.dir, name), "w", encoding="utf-8") as f:
            f.write(text)


def cmd_learn(args) -> int:
    memory, library = _open(args)
    if args.db:
        if not args.blobs:
            raise BundleError("--db needs --blobs")
        learned = learn_from_controller(memory, args.db, args.blobs, library)
    else:
        learned = learn_bundles(memory, _bundles(args), library)
    memory.save()
    _write_reports(memory, library)
    t = memory.trend()
    print(f"learned {len(learned)} new job(s); memory holds {t['jobs']} finished jobs, "
          f"{len(memory.proven())} proven lesson(s), {len(library.parts())} library part(s)")
    print(os.path.join(memory.dir, "REPORT.md"))
    return 0


def cmd_brief(args) -> int:
    memory, library = _open(args)
    request = None
    if args.request:
        with open(args.request, encoding="utf-8") as f:
            request = json.load(f)
        if not isinstance(request, dict):
            raise BundleError(f"{args.request} is not a request object")
    text = briefing(memory, library, str((request or {}).get("spec_text") or ""))
    result = (json.dumps(apply_to_request(request, text, instrument_id()), indent=1)
              if request is not None else text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(result + "\n")
    else:
        print(result)
    return 0


def cmd_gate(args) -> int:
    memory, library = _open(args)
    bundle = load_bundle(args.bundle)
    verdict = plan_gate(bundle, memory, library) if args.which == "plan" else test_gate(bundle, memory)
    verdict["instrument"] = instrument_id()
    print(json.dumps(verdict, indent=1))
    return 0        # a verdict was produced; read it from the JSON. Non-zero means no verdict.


def cmd_library(args) -> int:
    _, library = _open(args)
    bundle = load_bundle(args.bundle)
    if args.which == "match":
        print(json.dumps(library.match(bundle), indent=1))
        return 0
    contract = bundle.contract_for(args.module)
    if contract is None:
        raise BundleError(f"no contract for {args.module} in {bundle.job_id}")
    keep = ("key", "module_path", "score", "contract", "code", "tests", "jobs")
    print(json.dumps([{k: p.get(k) for k in keep} for p in library.examples(contract, args.k)], indent=1))
    return 0


def cmd_candidates(args) -> int:
    memory, _ = _open(args)
    print(render_candidates(memory), end="")
    return 0


def cmd_decide(args) -> int:
    memory, library = _open(args)
    cand = decide(memory, args.id, args.verdict, args.text)
    memory.save()
    _write_reports(memory, library)
    print(f"{args.id}: {cand['status']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bptools", description="Offline quality tools for the BigProg pipeline.")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("export", help="copy jobs out of the controller (read-only) into bundles")
    s.add_argument("--db", required=True)
    s.add_argument("--blobs", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--job")
    g.add_argument("--all", action="store_true")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_export)

    def bundles(name, fn, help_):
        s = sub.add_parser(name, help=help_)
        s.add_argument("bundles", nargs="+", metavar="BUNDLE")
        s.set_defaults(fn=fn)
        return s

    s = bundles("autopsy", cmd_autopsy, "explain how each job ended and what it cost")
    s.add_argument("--table", action="store_true")
    s.add_argument("--json", action="store_true")
    s = bundles("plancheck", cmd_plancheck, "check a plan before generation")
    s.add_argument("--model")
    s.add_argument("--json", action="store_true")
    bundles("calibrate", cmd_calibrate, "fit the size predictor from recorded jobs")
    s = bundles("testvet", cmd_testvet, "vet model-written tests against the contracts")
    s.add_argument("--exec", action="store_true", help="also run the tests against the bare skeleton")
    s.add_argument("--mutate", action="store_true", help="also plant bugs and count how many the tests catch")
    s.add_argument("--json", action="store_true")
    s = bundles("harden", cmd_harden, "static review and fuzzing of generated modules")
    s.add_argument("--exec", action="store_true", help="also fuzz public functions")
    s.add_argument("--json", action="store_true")
    s = bundles("all", cmd_all, "write a full report per job plus SUMMARY.md")
    s.add_argument("--out", required=True)
    s.add_argument("--exec", action="store_true", help="include the checks that execute generated code")
    s.add_argument("--model")

    def mem(name, fn, help_):
        s = sub.add_parser(name, help=help_)
        s.add_argument("--memory", required=True, metavar="DIR", help="memory directory (created on first learn)")
        s.set_defaults(fn=fn)
        return s

    s = mem("learn", cmd_learn, "learn from finished jobs: update memory, library, REPORT.md, CANDIDATES.md")
    s.add_argument("--db", help="controller database (copied, then the copy is read)")
    s.add_argument("--blobs")
    s.add_argument("bundles", nargs="*", metavar="BUNDLE")
    s = mem("brief", cmd_brief, "print the briefing, or add it to a request file")
    s.add_argument("--request", metavar="FILE", help="request JSON with spec_text")
    s.add_argument("--out", metavar="FILE")
    s = mem("gate", cmd_gate, "verdict and feedback on a plan or a test set, as JSON")
    s.add_argument("which", choices=("plan", "tests"))
    s.add_argument("bundle", metavar="BUNDLE")
    s = mem("library", cmd_library, "reuse hits and worked examples for a plan")
    s.add_argument("which", choices=("match", "examples"))
    s.add_argument("bundle", metavar="BUNDLE")
    s.add_argument("--module", help="module path, for examples")
    s.add_argument("-k", type=int, default=2)
    mem("candidates", cmd_candidates, "list rule candidates awaiting a decision")
    s = mem("decide", cmd_decide, "accept or reject a rule candidate")
    s.add_argument("id")
    s.add_argument("verdict", choices=("accept", "reject"))
    s.add_argument("--text", help="the lesson, in a sentence addressed to the model")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    warnings.simplefilter("ignore", SyntaxWarning)   # generated sources often carry sloppy escapes
    try:
        return args.fn(args)
    except (BundleError, MemoryFault, DecisionError, BriefError) as e:
        print(f"bptools: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except Exception as e:  # noqa: BLE001 - a crash must never look like a finding or a failed gate
        print(f"bptools: internal error, no result: {type(e).__name__}: {e}", file=sys.stderr)
        return 3
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
