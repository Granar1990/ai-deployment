"""Library of proven parts: modules from accepted jobs, kept for reuse and as worked examples.

A part is keyed by its contract together with the contracts it depends on, so an exact
hit means "this precise module, against these precise neighbours, was built and accepted".
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re

from bptools import autopsy as ap
from bptools.harden import _static_file

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_STOP = {"self", "def", "class", "return", "returns", "raise", "raises", "none", "str", "int", "float", "bool",
         "list", "dict", "the", "and", "for", "with", "not", "from", "import", "notimplementederror", "that",
         "this", "are", "when", "any", "value", "values"}


def _normal(text: str) -> str:
    try:
        return ast.unparse(ast.parse(text))
    except (SyntaxError, ValueError):
        return re.sub(r"\s+", " ", text or "").strip()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def contract_key(text: str, dep_contracts: dict | None = None) -> str:
    deps = sorted(_sha(_normal(t)) for t in (dep_contracts or {}).values() if isinstance(t, str))
    return _sha(_normal(text) + "\n" + "\n".join(deps))[:24]


def _words(text: str) -> set:
    return {w.lower() for w in _WORD.findall(text or "")} - _STOP


def _similarity(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _deps_of(bundle, path: str) -> dict:
    spec = bundle.spec_for(path)
    if isinstance(spec, dict) and isinstance(spec.get("dep_contracts"), dict):
        return spec["dep_contracts"]
    contracts = bundle.contracts()
    mods = ((bundle.plan or {}).get("plan") or {}).get("modules") or []
    for m in mods:
        if isinstance(m, dict) and m.get("path") == path:
            return {d: contracts[d] for d in m.get("depends_on") or [] if d in contracts}
    return {}


class Library:
    def __init__(self, path: str):
        self.dir = path
        self._parts = None

    def parts(self) -> list:
        if self._parts is None:
            self._parts = []
            if os.path.isdir(self.dir):
                for name in sorted(os.listdir(self.dir)):
                    f = os.path.join(self.dir, name, "part.json")
                    try:
                        with open(f, encoding="utf-8") as fh:
                            part = json.load(fh)
                    except (OSError, ValueError):
                        continue            # a damaged part is skipped, never trusted
                    if isinstance(part, dict) and part.get("key") == name and isinstance(part.get("code"), str):
                        self._parts.append(part)
        return self._parts

    def get(self, key: str):
        return next((p for p in self.parts() if p["key"] == key), None)

    def add(self, bundle) -> list:
        """Store every module of an accepted, model-written job that passes the static checks."""
        report = ap.autopsy(bundle)
        if report["category"] != "accepted" or not report["tokens_used"]:
            return []
        files, tests, added = bundle.files(), bundle.test_files(), []
        for path in bundle.impl_paths():
            contract, code = bundle.contract_for(path), files.get(path)
            if not isinstance(code, str) or not isinstance(contract, str):
                continue
            if any(f.severity == "error" for f in _static_file(path, code, contract)):
                continue
            deps = _deps_of(bundle, path)
            key = contract_key(contract, deps)
            spec = bundle.spec_for(path) or {}
            test_path = spec.get("test_path")
            part = {
                "key": key, "module_path": path, "package": spec.get("package"), "purpose": spec.get("purpose"),
                "contract": contract, "code": code, "test_path": test_path, "tests": tests.get(test_path),
                "dep_paths": sorted(deps), "lines": code.count("\n") + 1,
                "jobs": [bundle.job_id],
            }
            old = self.get(key)
            if old:
                if bundle.job_id in old.get("jobs", []):
                    continue
                part["jobs"] = old.get("jobs", []) + [bundle.job_id]   # built again and accepted again
                part["code"], part["tests"] = old["code"], old.get("tests")
            d = os.path.join(self.dir, key)
            os.makedirs(d, exist_ok=True)
            tmp = os.path.join(d, "part.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(part, f, indent=1, sort_keys=True)
            os.replace(tmp, os.path.join(d, "part.json"))
            self._parts = None
            added.append(key)
        return added

    def examples(self, contract_text: str, k: int = 2, min_score: float = 0.15, exclude: str | None = None) -> list:
        """Closest stored parts to a contract, by word overlap of contract text."""
        want = _words(contract_text)
        scored = [(_similarity(want, _words(p["contract"])), p) for p in self.parts() if p["key"] != exclude]
        scored = [(s, p) for s, p in scored if s >= min_score]
        scored.sort(key=lambda sp: (-sp[0], -len(sp[1].get("jobs", [])), sp[1]["key"]))
        return [dict(p, score=round(s, 3)) for s, p in scored[:k]]

    def relevant(self, text: str, k: int = 2, min_hits: int = 2) -> list:
        """Parts whose contract shares vocabulary with a free-text request."""
        want = _words(text)
        scored = []
        for p in self.parts():
            hits = len(want & _words(p["contract"] + " " + (p.get("purpose") or "") + " " + p["module_path"]))
            if hits >= min_hits:
                scored.append((hits, p))
        scored.sort(key=lambda sp: (-sp[0], -len(sp[1].get("jobs", [])), sp[1]["key"]))
        return [dict(p, score=h) for h, p in scored[:k]]

    def match(self, bundle, k: int = 2) -> dict:
        """Per planned module: an exact reuse hit, or the closest parts as worked examples."""
        out = {}
        for path in bundle.impl_paths():
            contract = bundle.contract_for(path)
            key = contract_key(contract, _deps_of(bundle, path))
            hit = self.get(key)
            out[path] = {"key": key, "reuse": key if hit else None,
                         "examples": [{"key": p["key"], "module_path": p["module_path"], "score": p["score"]}
                                      for p in self.examples(contract, k, exclude=key)]}
        return out
