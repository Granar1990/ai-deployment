"""Decides when Windows is idle enough (average CPU below the threshold) to run analysis."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

import psutil


class IdleGate:
    """Samples system CPU in the background and keeps a rolling window.

    The machine counts as idle only once a full window has been collected and its
    average is below ``threshold_pct``. ``recently_busy`` uses only the last few
    samples so a running cycle can stop quickly when someone starts using the PC.
    """

    def __init__(
        self,
        threshold_pct: float = 20.0,
        window_seconds: int = 300,
        sample_interval: float = 5.0,
        busy_abort_pct: float = 50.0,
        sampler: Callable[[], float] | None = None,
    ) -> None:
        self.threshold_pct = threshold_pct
        self.busy_abort_pct = busy_abort_pct
        self.sample_interval = sample_interval
        self._needed = max(1, int(window_seconds / sample_interval))
        self._samples: deque[float] = deque(maxlen=self._needed)
        self._sampler = sampler or (lambda: psutil.cpu_percent(interval=None))
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def sample(self) -> float:
        value = float(self._sampler())
        with self._lock:
            self._samples.append(value)
        return value

    def start(self) -> None:
        psutil.cpu_percent(interval=None)  # prime: the first reading is meaningless
        self._thread = threading.Thread(target=self._run, name="idle-gate", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.sample_interval):
            self.sample()

    @property
    def average(self) -> float | None:
        with self._lock:
            return sum(self._samples) / len(self._samples) if self._samples else None

    @property
    def window_full(self) -> bool:
        with self._lock:
            return len(self._samples) >= self._needed

    def is_idle(self) -> bool:
        avg = self.average
        return self.window_full and avg is not None and avg < self.threshold_pct

    def recently_busy(self, last_n: int = 3) -> bool:
        with self._lock:
            recent = list(self._samples)[-last_n:]
        return bool(recent) and (sum(recent) / len(recent)) > self.busy_abort_pct

    def status(self) -> dict:
        avg = self.average
        with self._lock:
            n = len(self._samples)
        return {
            "idle": self.is_idle(),
            "avg_cpu_pct": None if avg is None else round(avg, 1),
            "threshold_pct": self.threshold_pct,
            "samples": n,
            "samples_needed": self._needed,
        }

    def wait_until_idle(self, poll: float = 5.0, should_stop: Callable[[], bool] = lambda: False) -> bool:
        while not should_stop():
            if self.is_idle():
                return True
            time.sleep(poll)
        return False


def lower_own_priority() -> None:
    """Run below normal priority so analysis yields to anything you are doing."""
    p = psutil.Process()
    try:
        if hasattr(psutil, "BELOW_NORMAL_PRIORITY_CLASS"):  # Windows
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            p.nice(10)
    except (psutil.AccessDenied, OSError):
        pass
