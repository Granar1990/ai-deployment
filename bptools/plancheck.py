"""Static checks on a plan and its unit specs, before any generation is paid for."""
from __future__ import annotations

import os
import re

from bptools.contracts import ModuleApi, module_name, parse_all, parse_contract, ContractError
from bptools.findings import Finding

DEFAULT_MODEL = {"base": 12.0, "per_function": 14.0, "per_class": 10.0, "per_doc_line": 1.5, "n": 0}
FEATURES = ("base", "per_function", "per_class", "per_doc_line")
TOOL = "plancheck"


def _features(api: ModuleApi, contract_text: str) -> list:
    funcs = list(api.functions.values()) + [m for c in api.classes.values() for m in c.methods.values()]
    doc_chars = sum(len(f.doc) for f in funcs) + sum(len(c.doc) for c in api.classes.values())
    return [1.0, float(len(funcs)), float(len(api.classes)), doc_chars / 80.0]


def predict_lines(api: ModuleApi, contract_text: str, model: dict | None = None) -> int:
    m = model or DEFAULT_MODEL
    feats = _features(api, contract_text)
    lines = sum(m[k] * x for k, x in zip(FEATURES, feats))
    seen = m.get("seen")
    if seen and any(x > top for x, top in zip(feats[1:], seen)):
        # bigger than anything the fit was trained on: a fit from small modules under-predicts large ones
        lines = max(lines, sum(DEFAULT_MODEL[k] * x for k, x in zip(FEATURES, feats)))
    return int(round(lines))


def _solve(a, b):
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                k = m[r][col] / m[col][col]
                m[r] = [x - k * y for x, y in zip(m[r], m[col])]
    return [m[i][n] / m[i][i] for i in range(n)]


def samples(bundle) -> list:
    """[[features, generated lines], ...] for every module of the bundle that was generated."""
    out = []
    files = bundle.files()
    for path, text in bundle.contracts().items():
        if os.path.basename(path).startswith("__") or path not in files:
            continue
        try:
            api = parse_contract(text, path)
        except ContractError:
            continue
        out.append([_features(api, text), float(files[path].count("\n") + 1)])
    return out


def calibrate(bundles: list, ridge: float = 1.0) -> dict:
    """Fit the size predictor from recorded (contract, generated file) pairs."""
    return fit([s for b in bundles for s in samples(b)], ridge)


def fit(pairs: list, ridge: float = 1.0) -> dict:
    """Ridge regression pulled towards the default model, so a handful of samples
    adjusts the defaults instead of replacing them."""
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    w0 = [DEFAULT_MODEL[k] for k in FEATURES]
    if not xs:
        return dict(DEFAULT_MODEL)
    k = len(FEATURES)
    ata = [[sum(x[i] * x[j] for x in xs) + (ridge if i == j else 0.0) for j in range(k)] for i in range(k)]
    atb = [sum(x[i] * y for x, y in zip(xs, ys)) + ridge * w0[i] for i in range(k)]
    w = _solve(ata, atb) or w0
    model = {name: round(max(0.0, v), 3) for name, v in zip(FEATURES, w)}
    model["n"] = len(xs)
    model["seen"] = [max(x[i] for x in xs) for i in range(1, k)]
    return model


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _cycles(graph: dict) -> list:
    seen, out, found = set(), [], set()

    def visit(node, stack):
        if node in stack:
            cyc = stack[stack.index(node):]
            key = frozenset(cyc)
            if key not in found:
                found.add(key)
                out.append(cyc + [node])
            return
        if node in seen:
            return
        seen.add(node)
        for nxt in sorted(graph.get(node, ())):
            visit(nxt, stack + [node])

    for n in sorted(graph):
        visit(n, [])
    return out


def plancheck(bundle, model: dict | None = None) -> list:
    out = []
    contracts = bundle.contracts()
    if not contracts:
        return [Finding(TOOL, "nothing-to-check", "info", bundle.job_id, "no plan or unit contracts in this bundle")]
    apis, errors = parse_all(contracts)
    for path, err in errors.items():
        out.append(Finding(TOOL, "contract-syntax", "error", path, f"contract does not parse: {err}"))
    live = bundle.live_units()
    plan_mods = {m.get("path"): m for m in ((bundle.plan or {}).get("plan") or {}).get("modules") or []
                 if isinstance(m, dict)}
    by_name = {module_name(p): p for p in contracts}

    # dependency contracts handed to a unit must be the dependency's own contract
    for u in live:
        sp = u.get("spec") if isinstance(u.get("spec"), dict) else {}
        for dep_path, text in (sp.get("dep_contracts") or {}).items():
            own = contracts.get(dep_path)
            if own is None:
                out.append(Finding(TOOL, "dep-contract-drift", "error", u["unit_id"],
                                   f"depends on {dep_path}, which the plan does not define"))
            elif _norm(own) != _norm(text):
                out.append(Finding(TOOL, "dep-contract-drift", "error", u["unit_id"],
                                   f"its copy of the {dep_path} contract differs from that module's own contract"))

    graph = {}
    for mod, api in apis.items():
        path = by_name[mod]
        edges = set()
        for local, (target, name) in api.imports.items():
            if target.startswith("."):
                continue
            if target in apis:
                tgt = target
                if name and name != "*" and not apis[target].defines(name):
                    if f"{target}.{name}" in apis:
                        tgt = f"{target}.{name}"
                    else:
                        out.append(Finding(TOOL, "import-unresolved", "error", path,
                                           f"imports '{name}' from {by_name[target]}, whose contract does not define it"))
                edges.add(tgt)
        edges.discard(mod)
        graph[mod] = edges
        if os.path.basename(path).startswith("__"):
            continue

        # declared dependencies
        spec = bundle.spec_for(path) or {}
        declared = set(spec.get("dep_contracts") or {}) | set((plan_mods.get(path) or {}).get("depends_on") or [])
        if spec or path in plan_mods:
            for tgt in sorted(edges):
                tp = by_name[tgt]
                if not os.path.basename(tp).startswith("__") and tp not in declared:
                    out.append(Finding(TOOL, "dep-undeclared", "warn", path,
                                       f"contract imports {tp} but the plan does not list it as a dependency"))

        # module name shadowing a public function
        base = os.path.basename(path)[:-3]
        pkg = apis.get(mod.rpartition(".")[0])
        if base in api.functions or (pkg and base in pkg.imports and pkg.imports[base][1] == base
                                     and pkg.imports[base][0] != mod.rpartition(".")[0]):
            out.append(Finding(TOOL, "name-shadow", "warn", path,
                               f"module name '{base}' is also a public function name; "
                               f"'import' and attribute access on the package become ambiguous"))

        # size risk
        limit = int(spec.get("max_lines") or 350)
        predicted = predict_lines(api, contracts[path], model)
        est = (plan_mods.get(path) or {}).get("est_lines")
        if predicted >= 0.8 * limit:
            sev = "error" if predicted >= limit else "warn"
            out.append(Finding(TOOL, "size-risk", sev, path,
                               f"predicted about {predicted} lines against a limit of {limit}"
                               + (f" (plan estimated {est})" if est else "") + "; split the module before generating",
                               {"predicted": predicted, "limit": limit, "plan_est_lines": est}))

    for cyc in _cycles(graph):
        out.append(Finding(TOOL, "import-cycle", "error", by_name[cyc[0]],
                           "import cycle: " + " -> ".join(by_name[m] for m in cyc)))

    if bundle.units:
        tested = set()
        for u in live:
            sp = u.get("spec") if isinstance(u.get("spec"), dict) else {}
            if u.get("kind") == "test":
                tested.add(sp.get("module_path"))
        for path in bundle.impl_paths():
            if path not in tested:
                out.append(Finding(TOOL, "no-test-unit", "warn", path, "no test unit is planned for this module"))
    return out
