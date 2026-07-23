"""
Container resource sampling during load-test scenarios.

Peak memory per scenario is the number that turns "queries are heavy" into a
concrete docker-compose `mem_limit` and justifies the cohort/region caps —
OOM-kill is the top crash mode and it never shows up in app-level metrics
(the process simply dies).

Degrades gracefully: if docker isn't reachable, peak_mb is reported as None
and the benchmark still runs.
"""
from __future__ import annotations

import subprocess
import threading
import time


def _parse_mem(usage: str) -> float | None:
    """Parse the left side of docker stats MemUsage, e.g. '1.23GiB / 8GiB'."""
    try:
        value = usage.split("/")[0].strip()
        num = "".join(ch for ch in value if ch.isdigit() or ch == ".")
        unit = value[len(num):].strip().upper()
        n = float(num)
    except (ValueError, IndexError):
        return None
    factor = {"B": 1 / 1024**2, "KIB": 1 / 1024, "MIB": 1.0,
              "GIB": 1024.0, "KB": 1 / 1024, "MB": 1.0, "GB": 1024.0}
    return n * factor.get(unit, 1.0)


def docker_available(container: str) -> bool:
    try:
        r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}", container],
                           capture_output=True, text=True, timeout=10)
        return r.returncode == 0 and container in r.stdout
    except Exception:
        return False


class ResourceMonitor:
    """Poll `docker stats` in a background thread; report peak memory (MiB)."""

    def __init__(self, container: str, interval: float = 0.5):
        self.container = container
        self.interval = interval
        self.peak_mb: float | None = None
        self.samples: list[float] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._enabled = False

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                r = subprocess.run(
                    ["docker", "stats", "--no-stream", "--format",
                     "{{.MemUsage}}\t{{.CPUPerc}}", self.container],
                    capture_output=True, text=True, timeout=10,
                )
                if r.returncode == 0 and r.stdout.strip():
                    mb = _parse_mem(r.stdout.split("\t")[0])
                    if mb is not None:
                        self.samples.append(mb)
                        self.peak_mb = mb if self.peak_mb is None else max(self.peak_mb, mb)
            except Exception:
                pass
            self._stop.wait(self.interval)

    def __enter__(self) -> "ResourceMonitor":
        self._enabled = docker_available(self.container)
        if self._enabled:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
            time.sleep(self.interval)  # let one sample land
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    @property
    def mean_mb(self) -> float | None:
        return sum(self.samples) / len(self.samples) if self.samples else None
