"""Parse a contract skeleton (a Python stub with docstrings) into a ModuleApi."""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field


class ContractError(Exception):
    def __init__(self, msg, lineno=None):
        super().__init__(msg)
        self.lineno = lineno


@dataclass
class FuncSig:
    name: str
    params: list = field(default_factory=list)      # (name, annotation source | None), self/cls removed
    min_args: int = 0
    max_args: int | None = 0                         # None with *args
    kwargs: set = field(default_factory=set)         # every name accepted by keyword
    any_kwargs: bool = False
    returns: str | None = None
    doc: str = ""
    raises: set = field(default_factory=set)
    never_raises: set = field(default_factory=set)
    lineno: int = 0

    @property
    def may_return_none(self) -> bool:
        if self.returns is None:
            return True
        r = self.returns.strip().strip("'\"")
        return bool(re.search(r"\bNone\b|\bOptional\b|\bAny\b|\bobject\b", r))


@dataclass
class ClassApi:
    name: str
    methods: dict = field(default_factory=dict)
    fields: list = field(default_factory=list)
    doc: str = ""


@dataclass
class ModuleApi:
    path: str = ""
    functions: dict = field(default_factory=dict)
    classes: dict = field(default_factory=dict)
    constants: list = field(default_factory=list)
    imports: dict = field(default_factory=dict)      # local name -> (module, name | None)
    all_names: list | None = None

    def public_names(self) -> set:
        names = set(self.functions) | set(self.classes) | set(self.constants) | set(self.imports)
        return {n for n in names if not n.startswith("_")}

    def defines(self, name: str) -> bool:
        return name in self.functions or name in self.classes or name in self.constants or name in self.imports


_EXC = r"[A-Z][A-Za-z0-9_]*(?:Error|Exception|Exit|Interrupt|Warning|Iteration)"


def _doc_exceptions(doc: str):
    never = set()
    for m in re.finditer(r"[Nn]ever\s+raises?\s+([^.;\n]*)", doc):
        never |= set(re.findall(_EXC, m.group(1)))
    # Contracts word this many ways ("Raises X", "Propagates X unchanged", "X is raised when"),
    # so every exception named outside a "never raises" clause counts as documented.
    stripped = re.sub(r"[Nn]ever\s+raises?\s+[^.;\n]*", " ", doc)
    raises = set(re.findall(r"\b" + _EXC + r"\b", stripped))
    return raises, never


def _sig(node, is_method=False) -> FuncSig:
    a = node.args
    pos = list(a.posonlyargs) + list(a.args)
    static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list)
    if is_method and pos and not static:
        pos = pos[1:]
    n_default = len(a.defaults)
    doc = ast.get_docstring(node) or ""
    raises, never = _doc_exceptions(doc)
    kw = {p.arg for p in pos[len(a.posonlyargs):] + list(a.kwonlyargs)} if not (
        is_method and not static and a.posonlyargs) else {p.arg for p in list(a.args) + list(a.kwonlyargs)}
    return FuncSig(
        name=node.name,
        params=[(p.arg, ast.unparse(p.annotation) if p.annotation else None) for p in pos + list(a.kwonlyargs)],
        min_args=max(0, len(pos) - n_default),
        max_args=None if a.vararg else len(pos),
        kwargs=kw,
        any_kwargs=a.kwarg is not None,
        returns=ast.unparse(node.returns) if node.returns else None,
        doc=doc, raises=raises, never_raises=never, lineno=node.lineno)


def _targets(node):
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []


def parse_contract(text: str, path: str = "") -> ModuleApi:
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        raise ContractError(f"{e.msg} (line {e.lineno})", e.lineno) from None
    api = ModuleApi(path=path)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            api.functions[node.name] = _sig(node)
        elif isinstance(node, ast.ClassDef):
            cls = ClassApi(node.name, doc=ast.get_docstring(node) or "")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cls.methods[sub.name] = _sig(sub, is_method=True)
                else:
                    cls.fields += _targets(sub)
            api.classes[node.name] = cls
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            mod = "." * node.level + (node.module or "")
            for al in node.names:
                api.imports[al.asname or al.name] = (mod, al.name)
        elif isinstance(node, ast.Import):
            for al in node.names:
                api.imports[al.asname or al.name.split(".")[0]] = (al.name, None)
        else:
            for name in _targets(node):
                if name == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                    api.all_names = [e.value for e in node.value.elts if isinstance(e, ast.Constant)]
                else:
                    api.constants.append(name)
    return api


def module_name(path: str) -> str:
    """'pkg/mod.py' -> 'pkg.mod'; 'pkg/__init__.py' -> 'pkg'."""
    p = path[:-3] if path.endswith(".py") else path
    parts = [x for x in p.split("/") if x]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def parse_all(contracts: dict):
    """({dotted module: ModuleApi}, {path: ContractError}) for a path->text mapping."""
    apis, errors = {}, {}
    for path, text in sorted(contracts.items()):
        try:
            apis[module_name(path)] = parse_contract(text, path)
        except ContractError as e:
            errors[path] = e
    return apis, errors
