"""Export controller state into self-contained job bundles, and load them.

The controller database is opened read-only and the blob store is only read.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import contextmanager

SHA_RE = re.compile(r"^[0-9a-f]{64}$")
ACCEPTANCE_PATH = "tests/test_acceptance.py"


class BundleError(Exception):
    pass


def _signature(db_path: str) -> tuple:
    out = []
    for p in (db_path, db_path + "-wal"):
        try:
            st = os.stat(p)
            out.append((st.st_size, st.st_mtime_ns))
        except FileNotFoundError:
            out.append(None)
    return tuple(out)


@contextmanager
def snapshot(db_path: str, attempts: int = 3, work_dir: str | None = None):
    """A private copy of the controller database, so the live files are only ever read.

    Opening a live write-ahead-log database, even read-only, writes reader marks into its
    -shm file. Copying the database and its log and reading the copy touches nothing."""
    if not os.path.isfile(db_path):
        raise BundleError(f"no database at {db_path}")
    if work_dir:
        os.makedirs(work_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="bptools-snap-", dir=work_dir)
    try:
        copy = os.path.join(tmp, os.path.basename(db_path))
        for _ in range(attempts):
            before = _signature(db_path)
            shutil.copyfile(db_path, copy)
            if before[1] is not None:
                shutil.copyfile(db_path + "-wal", copy + "-wal")
            elif os.path.exists(copy + "-wal"):
                os.remove(copy + "-wal")
            if _signature(db_path) == before:
                break
            time.sleep(0.3)
        else:
            raise BundleError("controller database kept changing during the copy; try again later")
        yield copy
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _connect(db_path: str) -> sqlite3.Connection:
    if not os.path.isfile(db_path):
        raise BundleError(f"no database at {db_path}")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


FINISHED_STATES = ("ACCEPTED", "BLOCKED", "FAILED", "CANCELLED")   # same set as autopsy.TERMINAL


def list_jobs(db_path: str, finished_only: bool = False) -> list:
    con = _connect(db_path)
    try:
        rows = con.execute("select job_id, state from jobs order by created_at, job_id").fetchall()
    except sqlite3.OperationalError as e:      # the controller is mid-checkpoint: try again next time
        raise BundleError(f"controller database is busy ({e})") from None
    finally:
        con.close()
    return [r[0] for r in rows if not finished_only or r[1] in FINISHED_STATES]


def _loads(text):
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


class _Blobs:
    def __init__(self, root):
        self.root = root
        self.missing = []

    def get(self, sha):
        """Decoded blob (JSON when it parses, else text), or None when absent."""
        if not sha:
            return None
        if not SHA_RE.match(sha):
            self.missing.append(sha)
            return None
        path = os.path.join(self.root, sha[:2], sha)
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            self.missing.append(sha)
            return None
        text = raw.decode("utf-8", errors="replace")
        return _loads(text)


def _rows(con, sql, args):
    out = []
    for r in con.execute(sql, args):
        d = dict(r)
        for k in ("evidence_json", "result_json", "budget_json"):
            if k in d:
                d[k[:-5]] = _loads(d.pop(k))
        out.append(d)
    return out


def export_job(db_path: str, blob_root: str, job_id: str, out_dir: str) -> str:
    con = _connect(db_path)
    try:
        jobs = _rows(con, "select * from jobs where job_id=?", (job_id,))
        if not jobs:
            raise BundleError(f"no job {job_id}")
        job = jobs[0]
        blobs = _Blobs(blob_root)
        units = _rows(con, "select * from units where job_id=? order by unit_id", (job_id,))
        plan = None
        for u in units:
            u["spec"] = blobs.get(u.get("spec_sha"))
            u["result"] = blobs.get(u.get("result_sha"))
            u["feedback"] = blobs.get(u.get("feedback_sha"))
            if plan is None and isinstance(u["spec"], dict) and u["spec"].get("plan_sha"):
                plan = blobs.get(u["spec"]["plan_sha"])
        doc = {
            "bundle_schema": 1,
            "job": job,
            "request": blobs.get(job.get("request_sha")),
            "plan": plan,
            "units": units,
            "attempts": _rows(con, "select * from attempts where job_id=? order by created_at, unit_id, n", (job_id,)),
            "events": _rows(con, "select * from events where job_id=? order by seq", (job_id,)),
            "deps": [[r[0], r[1]] for r in con.execute(
                "select unit_id, dep_unit_id from unit_deps where job_id=? order by 1, 2", (job_id,))],
            "missing_blobs": sorted(set(blobs.missing)),
        }
    finally:
        con.close()
    dest = os.path.join(out_dir, job_id)
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, "job.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    return dest


class Bundle:
    def __init__(self, doc: dict, path: str = ""):
        self.path = path
        self.doc = doc
        self.job = doc.get("job") or {}
        self.units = doc.get("units") or []
        self.attempts = doc.get("attempts") or []
        self.events = doc.get("events") or []
        self.deps = [tuple(d) for d in doc.get("deps") or []]
        self.request = doc.get("request")
        self.plan = doc.get("plan") if isinstance(doc.get("plan"), dict) else None
        self.missing_blobs = doc.get("missing_blobs") or []

    @property
    def job_id(self) -> str:
        return self.job.get("job_id", os.path.basename(self.path) or "?")

    def skeleton(self) -> dict:
        sk = (self.plan or {}).get("skeleton")
        return dict(sk) if isinstance(sk, dict) else {}

    def acceptance_tests(self):
        t = (self.plan or {}).get("acceptance_tests")
        return t if isinstance(t, str) and t.strip() else None

    def live_units(self) -> list:
        """Latest non-superseded unit per target path."""
        best = {}
        for u in self.units:
            if u.get("state") == "SUPERSEDED" or not u.get("target_path"):
                continue
            cur = best.get(u["target_path"])
            if cur is None or (u.get("updated_at") or 0, u["unit_id"]) >= (cur.get("updated_at") or 0, cur["unit_id"]):
                best[u["target_path"]] = u
        return [best[k] for k in sorted(best)]

    @staticmethod
    def unit_text(unit):
        res = unit.get("result")
        if isinstance(res, dict) and isinstance(res.get("files"), dict):
            text = res["files"].get(unit.get("target_path"))
            if isinstance(text, str):
                return text
        return None

    def files(self) -> dict:
        out = {}
        for u in self.live_units():
            text = self.unit_text(u)
            if text is not None:
                out[u["target_path"]] = text
        return out

    def spec_for(self, path: str):
        for u in self.live_units():
            sp = u.get("spec")
            if isinstance(sp, dict) and u.get("kind") != "test" and (sp.get("module_path") or u.get("target_path")) == path:
                return sp
        return None

    def contracts(self) -> dict:
        """module path -> contract text, from the plan skeleton and unit specs."""
        out = {p: t for p, t in self.skeleton().items() if isinstance(t, str)}
        for u in self.live_units():
            sp = u.get("spec")
            if isinstance(sp, dict) and isinstance(sp.get("contract"), str):
                out[sp.get("module_path") or u["target_path"]] = sp["contract"]
        return out

    def contract_for(self, path: str):
        return self.contracts().get(path)

    def impl_paths(self) -> list:
        return sorted(p for p in self.contracts() if not os.path.basename(p).startswith("__"))

    def test_files(self) -> dict:
        out = {u["target_path"]: self.unit_text(u) for u in self.live_units() if u.get("kind") == "test"}
        out = {p: t for p, t in out.items() if t is not None}
        acc = self.acceptance_tests()
        if acc:
            out.setdefault(ACCEPTANCE_PATH, acc)
        return out

    def tree(self, skeleton_only: bool = False) -> dict:
        """Full source tree: skeleton, overlaid with results unless skeleton_only, plus tests."""
        tree = dict(self.contracts())
        if not skeleton_only:
            for p, t in self.files().items():
                tree[p] = t
        tree.update(self.test_files())
        return tree


def load_bundle(path: str) -> Bundle:
    f = os.path.join(path, "job.json") if os.path.isdir(path) else path
    try:
        with open(f, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as e:
        raise BundleError(f"not a bundle: {path} ({e})") from None
    if not isinstance(doc, dict) or "job" not in doc:
        raise BundleError(f"not a bundle: {path}")
    return Bundle(doc, os.path.dirname(f))


def expand(paths) -> list:
    """Bundle dirs from arguments; a directory of bundles expands to its children."""
    out = []
    for p in paths:
        if os.path.isfile(os.path.join(p, "job.json")) or os.path.isfile(p):
            out.append(p)
        elif os.path.isdir(p):
            kids = sorted(os.path.join(p, k) for k in os.listdir(p)
                          if os.path.isfile(os.path.join(p, k, "job.json")))
            if not kids:
                raise BundleError(f"no bundles under {p}")
            out.extend(kids)
        else:
            raise BundleError(f"not a bundle: {p}")
    return out
