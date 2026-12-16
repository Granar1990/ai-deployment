"""Command line: python3 -m bptools <command> ..."""
from __future__ import annotations

import argparse
import json
import os
import sys
import warnings
from collections import Counter

from bptools import autopsy as ap
from bptools.bundle import BundleError, expand, export_job, list_jobs, load_bundle
from bptools.dynvet import mutation_run, skeleton_run
from bptools.findings import has_errors, render_markdown, to_json
from bptools.harden import harden_fuzz, harden_static
from bptools.plancheck import calibrate, plancheck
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
    jobs = list_jobs(args.db) if args.all else [args.job]
    for j in jobs:
        print(export_job(args.db, args.blobs, j, args.out))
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
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    warnings.simplefilter("ignore", SyntaxWarning)   # generated sources often carry sloppy escapes
    try:
        return args.fn(args)
    except BundleError as e:
        print(f"bptools: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
