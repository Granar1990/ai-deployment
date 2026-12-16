"""Small AST mutations used to measure how much a test suite actually checks."""
from __future__ import annotations

import ast
import copy
from dataclasses import dataclass

CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
       ast.NotEq: ast.Eq, ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult,
       ast.FloorDiv: ast.Mult, ast.Mod: ast.Mult}
SYM = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
       ast.Is: "is", ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in", ast.Add: "+", ast.Sub: "-",
       ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%", ast.And: "and", ast.Or: "or"}


@dataclass
class Mutant:
    lineno: int
    op: str
    description: str
    source: str


def _skip_ids(tree) -> set:
    """Nodes never mutated: docstrings, annotations, `raise NotImplementedError`, the __main__ guard."""
    skip = set()

    def mark(node):
        for sub in ast.walk(node):
            skip.add(id(sub))

    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            mark(node)
        elif isinstance(node, ast.Raise):
            mark(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                if a.annotation:
                    mark(a.annotation)
            if node.returns:
                mark(node.returns)
        elif isinstance(node, ast.AnnAssign):
            mark(node.annotation)
        elif isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and \
                isinstance(node.test.left, ast.Name) and node.test.left.id == "__name__":
            mark(node)
    return skip


def _sites(tree) -> list:
    """(walk index, op, sub-index, lineno, description) for every possible mutation."""
    skip = _skip_ids(tree)
    out = []
    for i, node in enumerate(ast.walk(tree)):
        if id(node) in skip:
            continue
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Compare):
            for j, op in enumerate(node.ops):
                if type(op) in CMP:
                    out.append((i, "compare", j, line, f"'{SYM[type(op)]}' -> '{SYM[CMP[type(op)]]}'"))
        elif isinstance(node, ast.BinOp) and type(node.op) in BIN:
            out.append((i, "arith", 0, line, f"'{SYM[type(node.op)]}' -> '{SYM[BIN[type(node.op)]]}'"))
        elif isinstance(node, ast.BoolOp):
            other = ast.Or if isinstance(node.op, ast.And) else ast.And
            out.append((i, "bool", 0, line, f"'{SYM[type(node.op)]}' -> '{SYM[other]}'"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            out.append((i, "const", 0, line, f"{node.value} -> {not node.value}"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            out.append((i, "const", 0, line, f"{node.value!r} -> {node.value + 1!r}"))
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            out.append((i, "return", 0, line, "return value -> None"))
        elif isinstance(node, (ast.If, ast.While)):
            out.append((i, "negate", 0, line, "condition negated"))
    return out


def _apply(node, op, j):
    if op == "compare":
        node.ops[j] = CMP[type(node.ops[j])]()
    elif op == "arith":
        node.op = BIN[type(node.op)]()
    elif op == "bool":
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif op == "const":
        node.value = (not node.value) if isinstance(node.value, bool) else node.value + 1
    elif op == "return":
        node.value = ast.Constant(None)
    elif op == "negate":
        node.test = ast.UnaryOp(ast.Not(), node.test)


def mutants(source: str, limit: int = 60) -> list:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    sites = _sites(tree)
    if limit and len(sites) > limit:
        step = len(sites) / limit
        sites = [sites[int(k * step)] for k in range(limit)]
    out = []
    for i, op, j, line, desc in sites:
        clone = copy.deepcopy(tree)
        node = next(n for k, n in enumerate(ast.walk(clone)) if k == i)
        _apply(node, op, j)
        try:
            text = ast.unparse(ast.fix_missing_locations(clone)) + "\n"
            compile(text, "<mutant>", "exec")
        except (SyntaxError, ValueError, TypeError):
            continue
        out.append(Mutant(line, op, f"line {line}: {desc}", text))
    return out
