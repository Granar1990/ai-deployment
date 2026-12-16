"""Dynamic test vetting: run tests against the bare skeleton and against mutated code."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

from bptools.findings import Finding
from bptools.mutate import mutants
from bptools.runner import run_tests

TOOL = "testvet"
WEAK = 0.6


def skeleton_run(bundle, **limits) -> list:
    tree = bundle.tree(skeleton_only=True)
    if not bundle.test_files() or not bundle.contracts():
        return []
    res = run_tests(tree, **limits)
    if res.status != "ok":
        return [Finding(TOOL, "skeleton-run-failed", "info", bundle.job_id,
                        f"could not run the tests against the skeleton ({res.status})")]
    out = []
    for tid, status in sorted(res.tests.items()):
        if status == "pass":
            # Info, not a warning: contracts define data types, constants and patterns outright,
            # and tests of those legitimately pass before any code is generated.
            out.append(Finding(TOOL, "vacuous-test", "info", tid,
                               "passes against the bare skeleton: it checks only what the contract itself "
                               "already defines, not generated behaviour"))
    return out


def mutation_run(bundle, limit_per_module: int = 40, jobs: int = 2, **limits):
    """({module: stats}, findings). Only meaningful when the tests are green on the real code."""
    tree = bundle.tree()
    files = bundle.files()
    impl = [p for p in bundle.impl_paths()]
    missing = [p for p in impl if p not in files]
    if not bundle.test_files() or not impl:
        return {}, []
    if missing:
        return {}, [Finding(TOOL, "incomplete-tree", "info", bundle.job_id,
                            f"no generated code for {', '.join(missing)}; mutation run skipped")]
    base = run_tests(tree, **limits)
    if not base.green:
        bad = base.failing()
        return {}, [Finding(TOOL, "baseline-red", "info", bundle.job_id,
                            f"tests are not green on the generated code ({base.status}; "
                            f"{len(bad)} failing); mutation run skipped", {"failing": bad[:20]})]
    summary, out = {}, []

    def judge(args):
        path, m = args
        res = run_tests(dict(tree, **{path: m.source}), **limits)
        if res.status == "timeout":
            return path, m, "timeout"
        return path, m, "survived" if res.green else "killed"

    work = [(p, m) for p in impl for m in mutants(files[p], limit_per_module)]
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        verdicts = list(pool.map(judge, work))
    for path in impl:
        mine = [(m, v) for p, m, v in verdicts if p == path]
        stats = {"mutants": len(mine), "killed": sum(v == "killed" for _, v in mine),
                 "timeout": sum(v == "timeout" for _, v in mine),
                 "survived": [m.description for m, v in mine if v == "survived"]}
        summary[path] = stats
        if not mine:
            continue
        rate = (stats["killed"] + stats["timeout"]) / stats["mutants"]
        stats["kill_rate"] = round(rate, 3)
        msg = (f"tests caught {stats['killed'] + stats['timeout']} of {stats['mutants']} planted bugs "
               f"({round(100 * rate)}%)")
        if rate < WEAK and stats["mutants"] >= 5:
            out.append(Finding(TOOL, "weak-tests", "warn", path,
                               msg + "; missed, for example: " + "; ".join(stats["survived"][:4]),
                               {"kill_rate": stats["kill_rate"], "survived": stats["survived"]}))
        else:
            out.append(Finding(TOOL, "mutation-score", "info", path, msg,
                               {"kill_rate": stats["kill_rate"], "survived": stats["survived"]}))
    return summary, out
