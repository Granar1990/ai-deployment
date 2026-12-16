"""Persistent memory: what each finished job taught, with the evidence for it.

memory.json stores per-job facts only. Statistics, severities and the size model are
derived from those facts on demand, so learning a job twice changes nothing.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import replace

from bptools import autopsy as ap
from bptools.bundle import export_job, list_jobs, load_bundle, snapshot
from bptools.contracts import ContractError, parse_all, parse_contract
from bptools.findings import finding_key
from bptools.plancheck import DEFAULT_MODEL, _features, fit, plancheck, samples
from bptools.testvet import assert_fingerprints, testvet

DEMOTE_MIN_JOBS, DEMOTE_ACCEPTED_SHARE = 4, 0.75
PROMOTE_MIN_IMPLICATED = 3
NOISE_MIN_JOBS, NOISE_MARGIN = 6, 0.10
KEEP_BUNDLES = 50
MIN_SIZE_SAMPLES = 12   # a fit from a handful of small files badly under-predicts large ones
_RANK = {"info": 0, "warn": 1, "error": 2}


class MemoryFault(Exception):
    pass


def implicated(finding, report: dict) -> bool:
    """Did this finding point at what actually blocked the job?"""
    if report["category"] in ("accepted", "in_progress"):
        return False
    if finding.rule == "size-risk":
        return finding.where in report.get("size_rejected_paths", [])
    if finding.tool == "plancheck":
        # a plan fault is tied to the block when the recorded reason names the module the finding named
        path = finding.where.split("::", 1)[0]
        return "/" in path and path in report.get("reason", "")
    if finding.tool == "testvet" and "::" in finding.where:
        method = finding.where.rsplit("::", 1)[1].rsplit(".", 1)[-1]
        text = report.get("reason", "") + " " + " ".join(report.get("failing_tests", []))
        return method.startswith("test") and re.search(r"\b" + re.escape(method) + r"\b", text) is not None
    return False


def _rejected_size_samples(bundle) -> list:
    """Sizes of generations that were thrown away for the line limit (the store keeps no file for them)."""
    out = []
    units = {u["unit_id"]: u for u in bundle.units}
    for a in bundle.attempts:
        ev = a.get("evidence") if isinstance(a.get("evidence"), dict) else {}
        if a.get("stage") != "generate" or a.get("outcome") != "REJECTED":
            continue
        u = units.get(a.get("unit_id")) or {}
        sp = u.get("spec") if isinstance(u.get("spec"), dict) else {}
        if u.get("kind") == "test" or not isinstance(sp.get("contract"), str):
            continue
        for p in ev.get("problems") or []:
            m = re.search(r"file has (\d+) lines", str(p))
            if m:
                try:
                    api = parse_contract(sp["contract"])
                except ContractError:
                    continue
                out.append([_features(api, sp["contract"]), float(m.group(1))])
    return out


class Memory:
    def __init__(self, path: str, data: dict | None = None):
        self.dir = path
        self.data = data or {"schema": 1, "jobs": {}, "candidates": {}, "learned_rules": []}
        for k, v in (("jobs", {}), ("candidates", {}), ("learned_rules", [])):
            self.data.setdefault(k, v)

    @property
    def file(self) -> str:
        return os.path.join(self.dir, "memory.json")

    @classmethod
    def load(cls, path: str) -> "Memory":
        f = os.path.join(path, "memory.json")
        if not os.path.exists(f):
            return cls(path)
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
                raise ValueError("unexpected structure")
        except (OSError, ValueError) as e:
            raise MemoryFault(f"{f} is unreadable ({e}); fix or move it aside, it will not be overwritten") from None
        return cls(path, data)

    def save(self) -> None:
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.file)

    # --- learning ---------------------------------------------------------
    def is_learned(self, job_id: str) -> bool:
        return job_id in self.data["jobs"]

    def learned_rules(self) -> list:
        return list(self.data["learned_rules"])

    def learn(self, bundle) -> bool:
        """Record one finished job. False when it is still running or already known."""
        report = ap.autopsy(bundle)
        if report["category"] == "in_progress" or self.is_learned(bundle.job_id):
            return False
        findings = plancheck(bundle, self.size_model()) + testvet(bundle, self.learned_rules())
        keys = {}
        for f in findings:
            if f.severity == "info":
                continue
            k = keys.setdefault(finding_key(f), {"count": 0, "implicated": False, "severity": f.severity})
            k["count"] += 1
            k["implicated"] = k["implicated"] or implicated(f, report)
            if _RANK[f.severity] > _RANK[k["severity"]]:
                k["severity"] = f.severity
        accepted = report["category"] == "accepted"
        synthetic = not report["tokens_used"]     # no model work, whatever the outcome
        fps = set()
        if accepted and not synthetic:
            apis, _ = parse_all(bundle.contracts())
            for path, text in bundle.test_files().items():
                for per_test in assert_fingerprints(text, path, apis).values():
                    fps.update(per_test)
        job = bundle.job
        self.data["jobs"][bundle.job_id] = {
            "title": report["title"], "state": report["state"], "category": report["category"],
            "fault_side": report["fault_side"], "reason": report["reason"][:600],
            "failing_tests": report["failing_tests"][:20],
            "tokens_used": report["tokens_used"], "tokens_wasted": report["tokens_wasted"],
            "order": job.get("created_at") or job.get("updated_at") or 0,
            "synthetic": synthetic, "keys": keys,
            "size_samples": samples(bundle) + _rejected_size_samples(bundle),
            "fingerprints": sorted(fps),
        }
        from bptools.propose import propose   # late: propose reads this memory
        propose(self, bundle)
        return True

    # --- derived views ----------------------------------------------------
    def real_jobs(self) -> list:
        jobs = [dict(j, job_id=jid) for jid, j in self.data["jobs"].items() if not j.get("synthetic")]
        return sorted(jobs, key=lambda j: (j.get("order") or 0, j["job_id"]))

    def stats(self) -> dict:
        out = {}
        for j in self.real_jobs():
            for key, k in (j.get("keys") or {}).items():
                st = out.setdefault(key, {"fired": 0, "accepted": 0, "blocked": 0, "implicated": 0})
                st["fired"] += 1
                st["accepted" if j["category"] == "accepted" else "blocked"] += 1
                st["implicated"] += 1 if k.get("implicated") else 0
        return out

    def proven(self) -> list:
        st = self.stats()
        return sorted((k for k, v in st.items() if v["implicated"]),
                      key=lambda k: (-st[k]["implicated"], st[k]["accepted"], k))

    def effective_severity(self, key: str, severity: str, stats: dict | None = None) -> str:
        st = (stats if stats is not None else self.stats()).get(key)
        if not st or severity == "info":
            return severity
        if (st["fired"] >= DEMOTE_MIN_JOBS and not st["implicated"]
                and st["accepted"] / st["fired"] >= DEMOTE_ACCEPTED_SHARE):
            return "info"
        if st["fired"] >= NOISE_MIN_JOBS and not st["implicated"]:
            # fires on blocked jobs no more often than jobs block anyway: it tells us nothing
            jobs = self.real_jobs()
            base = sum(j["category"] != "accepted" for j in jobs) / len(jobs) if jobs else 0.0
            if st["blocked"] / st["fired"] <= base + NOISE_MARGIN:
                return "info"
        if severity == "warn" and st["implicated"] >= PROMOTE_MIN_IMPLICATED and st["implicated"] > st["accepted"]:
            return "error"
        return severity

    def effective(self, findings: list) -> list:
        """The same findings with severities adjusted by the evidence so far."""
        stats = self.stats()
        out = []
        for f in findings:
            key = finding_key(f)
            sev = self.effective_severity(key, f.severity, stats)
            data = dict(f.data, evidence=stats[key]) if key in stats else f.data
            out.append(replace(f, severity=sev, data=data))
        return out

    def accepted_fingerprints(self) -> dict:
        """fingerprint -> number of accepted jobs whose tests contain it."""
        out = {}
        for j in self.real_jobs():
            if j["category"] == "accepted":
                for fp in j.get("fingerprints") or []:
                    out[fp] = out.get(fp, 0) + 1
        return out

    def size_model(self) -> dict:
        pairs = [s for j in self.real_jobs() for s in j.get("size_samples") or []]
        return fit(pairs) if len(pairs) >= MIN_SIZE_SAMPLES else dict(DEFAULT_MODEL)

    def trend(self) -> dict:
        jobs = self.real_jobs()
        done = [j for j in jobs if j["category"] != "in_progress"]

        def rate(js):
            return round(sum(j["category"] == "accepted" for j in js) / len(js), 3) if js else None

        half = len(done) // 2
        used = sum(j["tokens_used"] for j in done)
        wasted = sum(j["tokens_wasted"] for j in done)
        explained = [j for j in done if j["category"] != "accepted"
                     and any(k.get("implicated") for k in (j.get("keys") or {}).values())]
        blocked = [j for j in done if j["category"] != "accepted"]
        top = max((j["tokens_used"] for j in explained), default=0)
        return {
            "largest_explained_job_tokens": top,
            "jobs": len(done), "accepted": sum(j["category"] == "accepted" for j in done),
            "pass_rate": rate(done), "pass_rate_first_half": rate(done[:half]) if half else None,
            "pass_rate_second_half": rate(done[half:]) if half else None, "pass_rate_last_5": rate(done[-5:]),
            "tokens_used": used, "tokens_wasted": wasted,
            "wasted_share": round(wasted / used, 3) if used else None,
            "blocked": len(blocked), "blocked_explained": len(explained),
            "tokens_on_explained_blocks": sum(j["tokens_used"] for j in explained),
            "synthetic_jobs_ignored": len(self.data["jobs"]) - len(jobs),
        }


def learn_bundles(memory: Memory, bundles: list, library=None) -> list:
    """Learn finished jobs oldest first; accepted ones also stock the library. Returns the job ids learned."""
    out = []
    for bundle in sorted(bundles, key=lambda b: (b.job.get("created_at") or 0, b.job_id)):
        if memory.learn(bundle):
            out.append(bundle.job_id)
            if library is not None:
                library.add(bundle)
    from bptools.propose import consolidate
    consolidate(memory)
    return out


def learn_from_controller(memory: Memory, db_path: str, blob_root: str, library=None) -> list:
    """Export (read-only) and learn every finished job the memory has not seen."""
    dest = os.path.join(memory.dir, "bundles")
    with snapshot(db_path, work_dir=memory.dir) as db:   # the live database is copied, never opened
        new = [j for j in list_jobs(db, finished_only=True) if not memory.is_learned(j)]   # skip running jobs
        bundles = [load_bundle(export_job(db, blob_root, j, dest)) for j in new]
    learned = learn_bundles(memory, bundles, library)
    prune_bundles(memory)
    return learned


def prune_bundles(memory: Memory, keep: int = KEEP_BUNDLES) -> list:
    """Delete exported copies of all but the newest jobs. The learned facts stay in memory.json."""
    import shutil
    dest = os.path.join(memory.dir, "bundles")
    jobs = sorted(memory.data["jobs"].items(), key=lambda kv: (kv[1].get("order") or 0, kv[0]))
    gone = []
    for job_id, _ in jobs[:-keep] if keep else jobs:
        d = os.path.join(dest, job_id)
        if os.path.isdir(d) and os.path.realpath(d).startswith(os.path.realpath(dest) + os.sep):
            shutil.rmtree(d)
            gone.append(job_id)
    return gone
