"""Static vetting of model-written tests against the contracts they are meant to check."""
from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass

from bptools.contracts import ClassApi, FuncSig, parse_all
from bptools.findings import Finding

TOOL = "testvet"
_FP_BUILTINS = {"getattr", "hasattr", "len", "isinstance", "type", "callable", "list", "tuple", "set", "dict",
                "str", "repr", "sorted", "id", "float", "int", "bool", "abs", "round"}
RAISE_ASSERTS = {"assertRaises", "assertRaisesRegex", "assertWarns", "assertWarnsRegex"}
UNITTEST_HELPERS = {"setUp", "tearDown", "addCleanup", "skipTest", "subTest", "enterContext",
                    "id", "shortDescription", "doCleanups", "run", "debug", "countTestCases"}


@dataclass
class Target:
    kind: str            # module | function | class | method | constant | missing | instance
    qual: str
    obj: object = None   # FuncSig | ClassApi | ModuleApi
    module: str = ""
    name: str = ""


def _chain(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return parts[::-1]
    return None


class _Resolver:
    def __init__(self, tree, apis):
        self.apis = apis
        self.names = {}       # local name -> ("module", dotted) | ("name", module, name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for al in node.names:
                    if al.asname:
                        self.names[al.asname] = ("module", al.name)
                    else:
                        self.names[al.name.split(".")[0]] = ("module", al.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for al in node.names:
                    self.names[al.asname or al.name] = ("name", node.module, al.name)

    def lookup(self, module, name, depth=0):
        """Resolve `name` inside planned module `module`."""
        api = self.apis.get(module)
        if api is None:
            return None
        if f"{module}.{name}" in self.apis:
            return Target("module", f"{module}.{name}", self.apis[f"{module}.{name}"], f"{module}.{name}")
        if name in api.functions:
            return Target("function", f"{module}.{name}", api.functions[name], module, name)
        if name in api.classes:
            return Target("class", f"{module}.{name}", api.classes[name], module, name)
        if name in api.constants:
            return Target("constant", f"{module}.{name}", None, module, name)
        if name in api.imports and depth < 5:
            tmod, tname = api.imports[name]
            if tname is None:
                return Target("module", tmod, self.apis.get(tmod), tmod) if tmod in self.apis else None
            got = self.lookup(tmod, tname, depth + 1)
            return got if got or tmod in self.apis else Target("constant", f"{module}.{name}", None, module, name)
        return Target("missing", f"{module}.{name}", None, module, name)

    def _walk(self, target, rest):
        for part in rest:
            if target is None:
                return None
            if target.kind == "module":
                target = self.lookup(target.module, part)
            elif target.kind in ("class", "instance"):
                cls = target.obj
                if part in cls.methods:
                    target = Target("method", f"{target.qual}.{part}", cls.methods[part], target.module, part)
                elif part in cls.fields:
                    return None
                else:
                    return None   # attributes of instances are not fully described by a contract
            else:
                return None
        return target

    def resolve(self, node, local_types=None):
        """Target for a Name/Attribute expression, or None when it is outside the planned modules."""
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call):
            inner = self.resolve(node.value.func, local_types)
            if inner and inner.kind == "class":
                return self._walk(Target("instance", inner.qual, inner.obj, inner.module), [node.attr])
            return None
        parts = _chain(node)
        if not parts:
            return None
        key = ".".join(parts[:2]) if parts[0] == "self" and len(parts) > 1 else parts[0]
        if local_types and key in local_types:
            cls = local_types[key]
            rest = parts[2:] if parts[0] == "self" else parts[1:]
            return self._walk(Target("instance", cls.qual, cls.obj, cls.module), rest)
        bound = self.names.get(parts[0])
        if bound is None:
            return None
        if bound[0] == "module":
            if bound[1] not in self.apis:
                return None
            start = Target("module", bound[1], self.apis[bound[1]], bound[1])
        else:
            start = self.lookup(bound[1], bound[2])
        return self._walk(start, parts[1:])


def _sig_of(target):
    if target is None:
        return None
    if target.kind in ("function", "method"):
        return target.obj
    if target.kind == "class":
        return target.obj.methods.get("__init__")
    return None


def _exc_names(node):
    if isinstance(node, ast.Tuple):
        return [n for e in node.elts for n in _exc_names(e)]
    parts = _chain(node)
    return [parts[-1]] if parts else []


def _is_subclass(child: str, parent: str) -> bool:
    c, p = getattr(builtins, child, None), getattr(builtins, parent, None)
    return isinstance(c, type) and isinstance(p, type) and issubclass(c, p)


def _literal(node):
    try:
        return True, ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False, None


def _is_none(node):
    return isinstance(node, ast.Constant) and node.value is None


def _self_assert(call):
    f = call.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "self":
        return f.attr
    return None


class _Vetter:
    def __init__(self, text, path, apis):
        self.path, self.apis, self.out = path, apis, []
        self.tree = ast.parse(text)
        self.res = _Resolver(self.tree, apis)
        self.equalities = {}   # call source -> list[(value, where)]
        self.fingerprints = {}  # test name -> [fingerprint of each assertion]

    def add(self, rule, sev, where, msg, **data):
        self.out.append(Finding(TOOL, rule, sev, f"{self.path}::{where}", msg, data))

    def run(self):
        self.check_imports()
        for node in self.tree.body:
            if isinstance(node, ast.ClassDef):
                setup_types = {}
                for fn in node.body:
                    if isinstance(fn, ast.FunctionDef) and fn.name in ("setUp", "setUpClass"):
                        setup_types.update(self.local_types(fn, {}))
                helpers = {fn.name for fn in node.body if isinstance(fn, ast.FunctionDef)}
                for fn in node.body:
                    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and fn.name.startswith("test"):
                        self.check_test(fn, f"{node.name}.{fn.name}", setup_types, helpers)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                self.check_test(node, node.name, {}, set())
        for src, seen in self.equalities.items():
            distinct = []
            for value, where in seen:
                if not any(value == v and type(value) is type(v) or (
                        isinstance(value, (int, float)) and isinstance(v, (int, float))
                        and not isinstance(value, bool) and not isinstance(v, bool) and value == v)
                        for v, _ in distinct):
                    distinct.append((value, where))
            if len(distinct) > 1:
                self.add("contradiction", "error", distinct[1][1],
                         f"{src} is asserted equal to {distinct[0][0]!r} in {distinct[0][1]} and to "
                         f"{distinct[1][0]!r} here; at most one can be right",
                         call=src, values=[repr(v) for v, _ in distinct])
        return self.out

    def check_imports(self):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom) and node.module in self.apis and not node.level:
                for al in node.names:
                    if al.name == "*":
                        continue
                    t = self.res.lookup(node.module, al.name)
                    if t is not None and t.kind == "missing":
                        self.add("unknown-name", "error", f"line {node.lineno}",
                                 f"imports '{al.name}' from {node.module}, which its contract does not define",
                                 module=node.module, name=al.name)

    def local_types(self, fn, base):
        types = dict(base)
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                t = self.res.resolve(node.value.func, types)
                if t and t.kind == "class":
                    for tgt in node.targets:
                        parts = _chain(tgt)
                        if parts and (len(parts) == 1 or (parts[0] == "self" and len(parts) == 2)):
                            types[".".join(parts)] = t
            elif isinstance(node, ast.With):
                for item in node.items:
                    if isinstance(item.context_expr, ast.Call) and isinstance(item.optional_vars, ast.Name):
                        t = self.res.resolve(item.context_expr.func, types)
                        if t and t.kind == "class":
                            types[item.optional_vars.id] = t
        return types

    def check_test(self, fn, where, setup_types, helpers):
        types = self.local_types(fn, setup_types)
        asserted = False
        in_raises = set()     # ids of Call nodes evaluated under an assertRaises
        raise_blocks = []     # (exception names, [call nodes], lineno)

        for node in ast.walk(fn):
            if isinstance(node, ast.Assert):
                asserted = True
            elif isinstance(node, ast.With):
                for item in node.items:
                    ce = item.context_expr
                    if isinstance(ce, ast.Call):
                        name = _self_assert(ce) or (_chain(ce.func) or [""])[-1]
                        if name in RAISE_ASSERTS or name == "raises":
                            asserted = True
                            calls = [c for stmt in node.body for c in ast.walk(stmt) if isinstance(c, ast.Call)]
                            in_raises.update(id(c) for c in calls)
                            raise_blocks.append((_exc_names(ce.args[0]) if ce.args else [], calls, node.lineno))
            elif isinstance(node, ast.Call):
                name = _self_assert(node)
                attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
                if name and (name.startswith("assert") or name == "fail"):
                    asserted = True
                elif name and name in helpers and name not in UNITTEST_HELPERS:
                    asserted = True      # a helper of the test class may assert
                elif attr.startswith("assert"):
                    asserted = True      # mock assertions and the like
                if name in RAISE_ASSERTS and len(node.args) >= 2:
                    fake = ast.Call(func=node.args[1], args=node.args[2:], keywords=node.keywords)
                    in_raises.add(id(fake))
                    raise_blocks.append((_exc_names(node.args[0]), [fake], node.lineno))

        fps = self.fingerprints.setdefault(where, [])
        for node in ast.walk(fn):
            if isinstance(node, ast.Assert):
                fps.append("assert " + self.norm(node.test, types))
            elif isinstance(node, ast.Call) and (_self_assert(node) or "").startswith("assert"):
                fps.append(f"{_self_assert(node)}({', '.join(self.norm(a, types) for a in node.args[:2])})")
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                name = _self_assert(node)
                if name:
                    self.check_assert(node, name, where, types)
                if id(node) not in in_raises:
                    self.check_call(node, where, types)
                self.check_attr_chain(node.func, where, types)
            elif isinstance(node, ast.Assert):
                self.check_plain_assert(node, where, types)

        for excs, calls, lineno in raise_blocks:
            self.check_raises(excs, calls, where, types)

        if not asserted:
            self.add("no-assert", "warn", where, "test makes no assertion; it can only fail by crashing")

    def norm(self, node, types) -> str:
        """An expression with its names abstracted to kinds, for assertion fingerprints."""
        if isinstance(node, ast.Constant):
            v = node.value
            if v is None:
                return "None"
            return "BOOL" if isinstance(v, bool) else "NUM" if isinstance(v, (int, float)) else \
                "STR" if isinstance(v, str) else "LIT"
        if isinstance(node, (ast.Name, ast.Attribute)):
            t = self.res.resolve(node, types)
            return t.kind.upper() if t else "VAR"
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FP_BUILTINS:
                return f"{node.func.id}({', '.join(self.norm(a, types) for a in node.args)})"
            t = self.res.resolve(node.func, types) if isinstance(node.func, (ast.Name, ast.Attribute)) else None
            return f"CALL:{t.kind.upper()}" if t else "CALL"
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return "SEQ"
        if isinstance(node, ast.Dict):
            return "MAP"
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return "not " + self.norm(node.operand, types)
        if isinstance(node, ast.Compare):
            parts = [self.norm(node.left, types)]
            for op, right in zip(node.ops, node.comparators):
                parts += [type(op).__name__, self.norm(right, types)]
            return " ".join(parts)
        return type(node).__name__

    # --- individual rules -------------------------------------------------
    def none_free_call(self, node, types):
        if not isinstance(node, ast.Call):
            return None
        t = self.res.resolve(node.func, types)
        sig = t.obj if t and t.kind in ("function", "method") else None
        if isinstance(sig, FuncSig) and not sig.may_return_none:
            return t
        return None

    def flag_none(self, t, where):
        self.add("expects-none", "error", where,
                 f"expects None from {t.qual}(), but its contract returns {t.obj.returns} and never None",
                 function=t.qual, returns=t.obj.returns)

    def check_assert(self, node, name, where, types):
        args = node.args
        if name == "assertIsNone" and args:
            t = self.none_free_call(args[0], types)
            if t:
                self.flag_none(t, where)
        elif name in ("assertEqual", "assertIs", "assertEquals") and len(args) >= 2:
            for a, b in ((args[0], args[1]), (args[1], args[0])):
                if _is_none(b):
                    t = self.none_free_call(a, types)
                    if t:
                        self.flag_none(t, where)
        if name in ("assertEqual", "assertEquals", "assertAlmostEqual") and len(args) >= 2:
            for a, b in ((args[0], args[1]), (args[1], args[0])):
                if isinstance(a, ast.Call) and not isinstance(b, ast.Call):
                    t = self.res.resolve(a.func, types)
                    ok, value = _literal(b)
                    pure = all(_literal(x)[0] for x in a.args) and all(_literal(k.value)[0] for k in a.keywords)
                    if ok and pure and t and t.kind == "function" and name != "assertAlmostEqual":
                        self.equalities.setdefault(ast.unparse(a), []).append((value, where))
                    break
        if name in ("assertIs", "assertIsNot") and len(args) >= 2:
            a, b = args[0], args[1]
            dynamic = [x for x in (a, b) if self.is_module_getattr(x, types)]
            if dynamic or all(isinstance(x, (ast.Name, ast.Attribute)) for x in (a, b)):
                ta, tb = [self.res.resolve(x, types) if isinstance(x, (ast.Name, ast.Attribute)) else None
                          for x in (a, b)]
                exported = dynamic or [t for t in (ta, tb) if t and t.kind in ("function", "class", "constant")]
                if exported:
                    self.add("identity-on-export", "warn", where,
                             f"asserts object identity between {ast.unparse(a)} and {ast.unparse(b)}; "
                             f"the contract fixes names and behaviour, not which object a re-export is",
                             names=[ast.unparse(a), ast.unparse(b)], variant="getattr" if dynamic else "direct")

    def is_module_getattr(self, node, types) -> bool:
        """getattr(<planned module>, ...): a re-export looked up by name."""
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and node.args:
            t = self.res.resolve(node.args[0], types) if isinstance(node.args[0], (ast.Name, ast.Attribute)) else None
            return bool(t and t.kind == "module")
        return False

    def check_plain_assert(self, node, where, types):
        t = node.test
        if isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], (ast.Is, ast.Eq)):
            for a, b in ((t.left, t.comparators[0]), (t.comparators[0], t.left)):
                if _is_none(b):
                    hit = self.none_free_call(a, types)
                    if hit:
                        self.flag_none(hit, where)

    def check_attr_chain(self, func, where, types):
        t = self.res.resolve(func, types) if isinstance(func, (ast.Name, ast.Attribute)) else None
        if t is not None and t.kind == "missing" and not t.name.startswith("__"):
            self.add("unknown-name", "error", where,
                     f"uses {t.qual}, which the contract of {t.module} does not define",
                     module=t.module, name=t.name)

    def check_call(self, node, where, types):
        t = self.res.resolve(node.func, types) if isinstance(node.func, (ast.Name, ast.Attribute)) else None
        sig = _sig_of(t)
        if not isinstance(sig, FuncSig):
            return
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            return
        npos = len(node.args)
        kws = [k.arg for k in node.keywords]
        problem = None
        if sig.max_args is not None and npos > sig.max_args:
            problem = f"passes {npos} positional argument(s); the contract accepts at most {sig.max_args}"
        else:
            unknown = [k for k in kws if k not in sig.kwargs and not sig.any_kwargs]
            pos_names = [p for p, _ in sig.params][: sig.max_args if sig.max_args is not None else None]
            filled = npos + sum(1 for k in kws if k in pos_names[npos:])
            if unknown:
                problem = f"passes unknown keyword(s) {', '.join(unknown)}"
            elif filled < sig.min_args:
                problem = f"passes {filled} of the {sig.min_args} required argument(s)"
        if problem:
            self.add("bad-arity", "error", where, f"calls {t.qual}() wrongly: {problem}", function=t.qual)

    def check_raises(self, excs, calls, where, types):
        sigs = []
        for c in calls:
            t = self.res.resolve(c.func, types) if isinstance(c.func, (ast.Name, ast.Attribute)) else None
            sig = _sig_of(t)
            if isinstance(sig, FuncSig):
                sigs.append((t, sig))
        if not sigs:
            return
        documented = set().union(*(s.raises for _, s in sigs))
        for exc in excs:
            forbidden = [t.qual for t, s in sigs if exc in s.never_raises]
            if forbidden and not any(exc in s.raises for _, s in sigs):
                self.add("raises-forbidden", "error", where,
                         f"expects {exc} from {forbidden[0]}(), whose contract says it never raises {exc}",
                         function=forbidden[0], exception=exc)
            elif (documented and exc != "TypeError" and exc not in documented
                  and not any(_is_subclass(d, exc) for d in documented)):
                self.add("raises-undocumented", "warn", where,
                         f"expects {exc}, but the contract of {sigs[0][0].qual}() documents only "
                         f"{', '.join(sorted(documented))}", exception=exc)


def vet_test_source(test_text: str, test_path: str, apis: dict, learned=None) -> list:
    """Findings for one test file. `learned` is a list of {"id", "fingerprints", "text"} rules."""
    try:
        v = _Vetter(test_text, test_path, apis)
    except SyntaxError as e:
        return [Finding(TOOL, "test-syntax", "error", f"{test_path}::line {e.lineno}",
                        f"test file does not parse: {e.msg}")]
    out = v.run()
    for rule in learned or []:
        wanted = set(rule.get("fingerprints") or [])
        for where, fps in v.fingerprints.items():
            hit = sorted(wanted.intersection(fps))
            if hit:
                out.append(Finding(TOOL, "learned-rule", "warn", f"{test_path}::{where}",
                                   f"matches learned rule {rule['id']}: {rule.get('text') or hit[0]}",
                                   {"variant": rule["id"], "fingerprints": hit}))
    return out


def assert_fingerprints(test_text: str, test_path: str, apis: dict) -> dict:
    """test name -> assertion fingerprints (names abstracted to kinds); {} when the file does not parse."""
    try:
        v = _Vetter(test_text, test_path, apis)
    except SyntaxError:
        return {}
    v.run()
    return v.fingerprints


def testvet(bundle, learned=None) -> list:
    tests = bundle.test_files()
    if not tests:
        return [Finding(TOOL, "nothing-to-check", "info", bundle.job_id, "no test files in this bundle")]
    apis, _errors = parse_all(bundle.contracts())
    out = []
    for path in sorted(tests):
        out += vet_test_source(tests[path], path, apis, learned)
    return out
