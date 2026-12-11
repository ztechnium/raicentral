"""Authorization performance metrics (RAI-WP02).

Pure helpers for reproducible P50/P95/P99 and throughput reporting.
Absolute latency SLOs are environment-specific; CI asserts math and harness shape.
"""

from __future__ import annotations

import platform
import statistics
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Sequence


@dataclass(frozen=True)
class HardwareProfile:
    system: str
    release: str
    machine: str
    processor: str
    python_version: str
    cpu_count: int | None

    @classmethod
    def capture(cls) -> HardwareProfile:
        return cls(
            system=platform.system(),
            release=platform.release(),
            machine=platform.machine(),
            processor=platform.processor() or "unknown",
            python_version=platform.python_version(),
            cpu_count=os_cpu_count(),
        )


def os_cpu_count() -> int | None:
    import os

    return os.cpu_count()


def percentile(samples_ms: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile on a non-empty sample (pct in 0..100)."""
    if not samples_ms:
        raise ValueError("samples_ms must be non-empty")
    if pct < 0 or pct > 100:
        raise ValueError("pct must be between 0 and 100 inclusive")
    ordered = sorted(float(x) for x in samples_ms)
    if pct == 0:
        return ordered[0]
    if pct == 100:
        return ordered[-1]
    rank = max(1, int(round((pct / 100.0) * len(ordered))))
    return ordered[rank - 1]


def throughput_rps(count: int, elapsed_s: float) -> float:
    if count < 0:
        raise ValueError("count must be >= 0")
    if elapsed_s <= 0:
        raise ValueError("elapsed_s must be > 0")
    return float(count) / float(elapsed_s)


@dataclass
class ScenarioReport:
    name: str
    iterations: int
    concurrency: int
    samples_ms: list[float]
    p50_ms: float
    p95_ms: float
    p99_ms: float
    mean_ms: float
    min_ms: float
    max_ms: float
    elapsed_s: float
    throughput_rps: float
    outcomes: dict[str, int] = field(default_factory=dict)

    def to_dict(self, *, include_samples: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if not include_samples:
            data.pop("samples_ms", None)
        return data


@dataclass
class AuthorizationPerfReport:
    hardware: HardwareProfile
    scenarios: list[ScenarioReport]
    notes: list[str] = field(default_factory=list)

    def to_dict(self, *, include_samples: bool = False) -> dict[str, Any]:
        return {
            "hardware": asdict(self.hardware),
            "scenarios": [
                s.to_dict(include_samples=include_samples) for s in self.scenarios
            ],
            "notes": list(self.notes),
        }


def measure_scenario(
    name: str,
    *,
    iterations: int,
    concurrency: int,
    invoke: Callable[[int], str],
) -> ScenarioReport:
    """Time ``invoke(i)`` for i in range(iterations).

    ``invoke`` returns an outcome label (e.g. ``allow`` / ``deny``) counted in
    the report. ``concurrency`` is recorded for reproducibility; this helper is
    sequential. Parallel runners should call it per worker and merge externally,
    or pass concurrency metadata after aggregating samples.
    """
    if iterations < 1:
        raise ValueError("iterations must be >= 1")
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")

    samples: list[float] = []
    outcomes: dict[str, int] = {}
    started = time.perf_counter()
    for i in range(iterations):
        t0 = time.perf_counter()
        label = invoke(i)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        samples.append(dt_ms)
        outcomes[label] = outcomes.get(label, 0) + 1
    elapsed = time.perf_counter() - started
    return ScenarioReport(
        name=name,
        iterations=iterations,
        concurrency=concurrency,
        samples_ms=samples,
        p50_ms=percentile(samples, 50),
        p95_ms=percentile(samples, 95),
        p99_ms=percentile(samples, 99),
        mean_ms=float(statistics.fmean(samples)),
        min_ms=min(samples),
        max_ms=max(samples),
        elapsed_s=elapsed,
        throughput_rps=throughput_rps(iterations, elapsed),
        outcomes=outcomes,
    )


def merge_worker_samples(
    name: str,
    *,
    concurrency: int,
    worker_samples_ms: Sequence[Sequence[float]],
    worker_outcomes: Sequence[dict[str, int]],
    wall_elapsed_s: float,
) -> ScenarioReport:
    """Combine per-worker samples into one scenario report (parallel bench)."""
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    samples = [s for worker in worker_samples_ms for s in worker]
    if not samples:
        raise ValueError("no samples to merge")
    outcomes: dict[str, int] = {}
    for part in worker_outcomes:
        for key, value in part.items():
            outcomes[key] = outcomes.get(key, 0) + int(value)
    return ScenarioReport(
        name=name,
        iterations=len(samples),
        concurrency=concurrency,
        samples_ms=list(samples),
        p50_ms=percentile(samples, 50),
        p95_ms=percentile(samples, 95),
        p99_ms=percentile(samples, 99),
        mean_ms=float(statistics.fmean(samples)),
        min_ms=min(samples),
        max_ms=max(samples),
        elapsed_s=wall_elapsed_s,
        throughput_rps=throughput_rps(len(samples), wall_elapsed_s),
        outcomes=outcomes,
    )
