"""Hardening checks for accepted programs: static review and fuzzing against the contract."""
from __future__ import annotations

import ast
import builtins
import json
import os
import random
import re

from bptools.contracts import ContractError, module_name, parse_contract
from bptools.findings import Finding
from bptools.runner import run_driver

TOOL = "harden"
DANGEROUS = {"eval", "exec", "__import__", "os.system", "os.popen", "pickle.loads", "pickle.load",
             "marshal.loads", "os.execv", "os.execve"}

VALUES = {
    "float": [1.0, 0.0, -1.0, 0.5, 100.0, -0.0, 1e308, -1e308, 1e-308, float("nan"), float("inf"), float("-inf"), 3],
    "int": [1, 0, -1, 2, 10, -10, 2 ** 31, -(2 ** 31), 2 ** 63],
    "str": ["a", "", " ", "0", "-1", "1.5", "1 + 1", "\n", "None", "\x00", "üñïçødé",
            "a" * 10000],
    "bool": [True, False],
}

FUZZ_DRIVER = r'''
import importlib, json, signal, sys
work, out_path, module, spec_path = sys.argv[1:5]
sys.path.insert(0, work)
spec = json.load(open(spec_path))
out = {"import_error": None, "calls": []}

class Hang(BaseException):
    pass

def on_alarm(signum, frame):
    raise Hang()

signal.signal(signal.SIGALRM, on_alarm)
try:
    mod = importlib.import_module(module)
except BaseException as e:
    out["import_error"] = type(e).__name__ + ": " + str(e)[:200]
    mod = None
devnull = open("/dev/null", "w")
real_out, real_err = sys.stdout, sys.stderr
sys.stdout = sys.stderr = devnull
if mod is not None:
    for name, cases in spec.items():
        fn = getattr(mod, name, None)
        if fn is None:
            continue
        for args in cases:
            signal.setitimer(signal.ITIMER_REAL, 2.0)
            try:
                fn(*args)
                res = None
            except Hang:
                res = "<hang>"
            except BaseException as e:
                res = type(e).__name__
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
            if res is not None:
                out["calls"].append([name, args, res])
with open(out_path, "w") as f:
    json.dump(out, f)
'''


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _param_names(fn, is_method):
    a = fn.args
    pos = [p.arg for p in a.posonlyargs + a.args]
    static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list)
    if is_method and pos and not static:
        pos = pos[1:]
    return pos, len(a.defaults)


def _is_stub(fn) -> bool:
    body = [s for s in fn.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
    if len(body) != 1 or not isinstance(body[0], ast.Raise) or body[0].exc is None:
        return False
    exc = body[0].exc
    return (_dotted(exc.func) if isinstance(exc, ast.Call) else _dotted(exc)) == "NotImplementedError"


def _check_sig(out, path, qual, sig, fn, is_method):
    names, n_default = _param_names(fn, is_method)
    want = [p for p, _ in sig.params][: sig.max_args if sig.max_args is not None else len(sig.params)]
    extra = names[len(want):]
    if names[: len(want)] != want or len(extra) > n_default:
        out.append(Finding(TOOL, "signature-drift", "error", f"{path}::{qual}",
                           f"parameters are ({', '.join(names)}) but the contract says ({', '.join(want)})"))
    elif len(names) - n_default > sig.min_args:
        out.append(Finding(TOOL, "signature-drift", "error", f"{path}::{qual}",
                           "requires arguments that the contract declares optional"))
    if _is_stub(fn):
        out.append(Finding(TOOL, "stub-left", "error", f"{path}::{qual}",
                           "still raises NotImplementedError; the unit was never implemented"))


def _static_file(path, text, contract_text):
    out = []
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        return [Finding(TOOL, "impl-syntax", "error", f"{path}::line {e.lineno}", f"does not parse: {e.msg}")]
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            out.append(Finding(TOOL, "bare-except", "warn", f"{path}::line {node.lineno}",
                               "bare 'except:' also swallows KeyboardInterrupt and SystemExit"))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                        isinstance(d, ast.Call) and _dotted(d.func) in ("list", "dict", "set")):
                    out.append(Finding(TOOL, "mutable-default", "warn", f"{path}::{node.name}",
                                       "mutable default argument is shared between calls"))
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            shell = any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                        for k in node.keywords)
            if name in DANGEROUS or (name and name.startswith("subprocess.") and shell):
                out.append(Finding(TOOL, "dangerous-call", "error", f"{path}::line {node.lineno}",
                                   f"calls {name}{' with shell=True' if shell else ''}"))
    if contract_text is None:
        return out
    try:
        api = parse_contract(contract_text, path)
    except ContractError:
        return out
    defined = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined[node.name] = node
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for al in node.names:
                defined[al.asname or al.name.split(".")[0]] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        defined[n.id] = node
    for name in sorted(set(api.functions) | set(api.classes) | set(api.constants)):
        if name not in defined:
            out.append(Finding(TOOL, "missing-public", "error", f"{path}::{name}",
                               "is in the contract but not in the generated module"))
    for name, sig in api.functions.items():
        fn = defined.get(name)
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _check_sig(out, path, name, sig, fn, False)
    for cname, capi in api.classes.items():
        cls = defined.get(cname)
        if not isinstance(cls, ast.ClassDef):
            continue
        methods = {n.name: n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for mname, sig in capi.methods.items():
            if mname not in methods:
                out.append(Finding(TOOL, "missing-public", "error", f"{path}::{cname}.{mname}",
                                   "is in the contract but not in the generated class"))
            else:
                _check_sig(out, path, f"{cname}.{mname}", sig, methods[mname], True)
    return out


def harden_static(bundle) -> list:
    files = bundle.files()
    contracts = bundle.contracts()
    impl = [p for p in sorted(files) if p in contracts or not os.path.basename(p).startswith("test")]
    impl = [p for p in impl if not p.startswith("tests/")]
    if not impl:
        return [Finding(TOOL, "nothing-to-check", "info", bundle.job_id, "no generated modules in this bundle")]
    out = []
    for path in impl:
        out += _static_file(path, files[path], contracts.get(path))
    return out


def _kind(annotation):
    """(base type name | None, optional?) for an annotation source string."""
    if annotation is None:
        return None, False
    a = annotation.strip().strip("'\"")
    optional = False
    m = re.fullmatch(r"(?:typing\.)?Optional\[(.+)\]", a)
    if m:
        a, optional = m.group(1).strip(), True
    parts = [p.strip() for p in a.split("|")]
    if "None" in parts:
        optional = True
        parts = [p for p in parts if p != "None"]
    if len(parts) == 1 and parts[0] in VALUES:
        return parts[0], optional
    return None, optional


def _cases(sig, n, rng):
    pools = []
    for _, ann in sig.params:
        kind, optional = _kind(ann)
        if kind is None:
            return None
        pools.append(VALUES[kind] + ([None] if optional else []))
    if not pools:
        return [[]]
    cases = []
    for i, pool in enumerate(pools):          # every value of every parameter at least once
        for v in pool:
            cases.append([v if j == i else p[0] for j, p in enumerate(pools)])
    while len(cases) < n + sum(len(p) for p in pools):
        cases.append([rng.choice(p) for p in pools])
    seen, out = set(), []
    for c in cases:
        key = repr(c)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def _documented(exc: str, names: set) -> bool:
    e = getattr(builtins, exc, None)
    for n in names:
        b = getattr(builtins, n, None)
        if n == exc or (isinstance(e, type) and isinstance(b, type) and issubclass(e, b)):
            return True
    return False


def harden_fuzz(bundle, cases_per_function: int = 40, seed: int = 0, **limits) -> list:
    files, contracts = bundle.files(), bundle.contracts()
    impl = [p for p in bundle.impl_paths()]
    if not impl:
        return []
    missing = [p for p in impl if p not in files]
    if missing:
        return [Finding(TOOL, "incomplete-tree", "info", bundle.job_id,
                        f"no generated code for {', '.join(missing)}; fuzzing skipped")]
    tree = {p: t for p, t in bundle.tree().items() if not p.startswith("tests/")}
    rng = random.Random(seed)
    out, skipped = [], []
    for path in impl:
        try:
            api = parse_contract(contracts[path], path)
        except ContractError:
            continue
        spec = {}
        for name, sig in sorted(api.functions.items()):
            cases = None if name.startswith("_") else _cases(sig, cases_per_function, rng)
            if cases is None:
                skipped.append(f"{path}::{name}")
            else:
                spec[name] = cases
        skipped += [f"{path}::{c}.{m}" for c, capi in sorted(api.classes.items()) for m in sorted(capi.methods)]
        if not spec:
            continue
        run_files = dict(tree, **{"_bp_fuzz_spec.json": json.dumps(spec)})
        status, data, _ = run_driver(run_files, FUZZ_DRIVER, [module_name(path), "_bp_fuzz_spec.json"], **limits)
        if status != "ok" or not isinstance(data, dict):
            out.append(Finding(TOOL, "fuzz-timeout", "error", path,
                               f"fuzzing this module ended in a {status}; a call hangs or exhausts resources"))
            continue
        if data.get("import_error"):
            out.append(Finding(TOOL, "impl-import", "error", path, f"module does not import: {data['import_error']}"))
            continue
        first = {}
        for name, args, exc in data.get("calls") or []:
            first.setdefault((name, exc), args)
        for (name, exc), args in sorted(first.items(), key=lambda kv: kv[0]):
            sig = api.functions[name]
            call = f"{name}({', '.join(repr(a) if not isinstance(a, str) or len(a) < 40 else repr(a[:20]) + '...' for a in args)})"
            where = f"{path}::{name}"
            if exc == "<hang>":
                out.append(Finding(TOOL, "fuzz-timeout", "error", where, f"{call} did not return within 2 s",
                                   {"args": args}))
            elif exc == "NotImplementedError":
                continue
            elif exc in sig.never_raises:
                out.append(Finding(TOOL, "forbidden-exception", "error", where,
                                   f"{call} raises {exc}, which the contract says is never raised", {"args": args}))
            elif not _documented(exc, sig.raises):
                out.append(Finding(TOOL, "undocumented-exception", "warn", where,
                                   f"{call} raises {exc}; the contract documents "
                                   f"{', '.join(sorted(sig.raises)) or 'no exceptions'}", {"args": args}))
    if skipped:
        out.append(Finding(TOOL, "fuzz-skipped", "info", bundle.job_id,
                           f"{len(skipped)} function(s)/method(s) not fuzzed (parameter types beyond "
                           f"int, float, str, bool, or methods)", {"skipped": skipped}))
    return out
