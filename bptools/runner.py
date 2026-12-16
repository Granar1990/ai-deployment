"""Run a generated source tree's unittest modules in a resource-limited child process.

Used only when the caller passes --exec. The limits guard against accidents
(runaway loops, memory blow-ups); this is not a security sandbox.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

DRIVER = r'''
import json, sys, unittest
work, out_path, mods = sys.argv[1], sys.argv[2], sys.argv[3:]
sys.path.insert(0, work)
results = {}

class R(unittest.TestResult):
    def _set(self, test, status):
        tid = test.id()
        if "_FailedTest" in tid or "ModuleImportFailure" in tid:
            tid = "import:" + tid.rsplit(".", 1)[-1]
        results[tid] = status
    def addSuccess(self, test): self._set(test, "pass")
    def addFailure(self, test, err): self._set(test, "fail")
    def addError(self, test, err): self._set(test, "error")
    def addSkip(self, test, reason): self._set(test, "skip")
    def addExpectedFailure(self, test, err): self._set(test, "pass")
    def addUnexpectedSuccess(self, test): self._set(test, "fail")

loader = unittest.TestLoader()
suite = unittest.TestSuite()
for m in mods:
    try:
        suite.addTests(loader.loadTestsFromName(m))
    except BaseException as e:
        results["import:" + m] = "error"
devnull = open("/dev/null", "w")
sys.stdout = sys.stderr = devnull
try:
    suite.run(R())
except BaseException:
    results["driver:crash"] = "error"
with open(out_path, "w") as f:
    json.dump(results, f)
'''


@dataclass
class RunResult:
    status: str                       # ok | timeout | crash
    tests: dict = field(default_factory=dict)
    output: str = ""

    @property
    def green(self) -> bool:
        return self.status == "ok" and bool(self.tests) and all(v in ("pass", "skip") for v in self.tests.values())

    def failing(self) -> list:
        return sorted(t for t, v in self.tests.items() if v in ("fail", "error"))


def test_modules(tree: dict) -> list:
    out = []
    for path in sorted(tree):
        base = os.path.basename(path)
        if base.startswith("test") and base.endswith(".py"):
            out.append(path[:-3].replace("/", "."))
    return out


def write_tree(files: dict, root: str) -> None:
    dirs = set()
    for rel, text in files.items():
        rel = os.path.normpath(rel)
        if rel.startswith("..") or os.path.isabs(rel):
            raise ValueError(f"path escapes the work directory: {rel}")
        full = os.path.join(root, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
        d = os.path.dirname(rel)
        while d and rel.endswith(".py"):
            dirs.add(d)
            d = os.path.dirname(d)
    for d in dirs:
        init = os.path.join(root, d, "__init__.py")
        if not os.path.exists(init):
            open(init, "w").close()


def _limits(cpu_s: int, mem_mb: int):
    def apply():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem_mb << 20, mem_mb << 20))
        except (ValueError, OSError):
            pass
        resource.setrlimit(resource.RLIMIT_FSIZE, (50 << 20, 50 << 20))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def run_driver(files: dict, driver_src: str, argv: list, timeout_s: float = 20,
               cpu_s: int = 20, mem_mb: int = 1024):
    """Run `driver_src` as `driver.py <work> <out_path> *argv` over a temp copy of `files`.

    Returns (status, data, output): status is ok | timeout | crash, data is whatever JSON
    the driver wrote to out_path (None unless status is ok).
    """
    with tempfile.TemporaryDirectory(prefix="bptools-") as tmp:
        work = os.path.join(tmp, "work")
        os.makedirs(work)
        write_tree(files, work)
        driver = os.path.join(tmp, "driver.py")
        with open(driver, "w") as f:
            f.write(driver_src)
        out_path = os.path.join(tmp, "results.json")
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", driver, work, out_path, *argv],
            cwd=work, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "TMPDIR": tmp},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True, preexec_fn=_limits(cpu_s, mem_mb))
        try:
            output, _ = proc.communicate(timeout=timeout_s)
            status = "ok"
        except subprocess.TimeoutExpired:
            status = "timeout"
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            output, _ = proc.communicate()
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)   # reap anything the child left behind
            except (ProcessLookupError, PermissionError):
                pass
        data = None
        if status == "ok":
            try:
                with open(out_path) as f:
                    data = json.load(f)
            except (OSError, ValueError):
                status = "timeout" if proc.returncode in (-signal.SIGXCPU, -signal.SIGKILL) else "crash"
        return status, data, (output or b"").decode("utf-8", "replace")[-4000:]


def run_tests(files: dict, modules: list | None = None, timeout_s: float = 20,
              cpu_s: int = 20, mem_mb: int = 1024) -> RunResult:
    """Write `files` to a temp dir and run the given unittest modules there."""
    modules = test_modules(files) if modules is None else modules
    if not modules:
        return RunResult("ok", {}, "no test modules")
    status, data, output = run_driver(files, DRIVER, modules, timeout_s, cpu_s, mem_mb)
    return RunResult(status, data if isinstance(data, dict) else {}, output)
