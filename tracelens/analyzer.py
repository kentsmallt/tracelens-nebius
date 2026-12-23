"""Deterministic local pre-flight telemetry parser and Nebius Token Factory cost estimator."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# Official Nebius Token Factory serverless pricing for nvidia/Nemotron-3.5-Super-VL
NEMOTRON_PRICING = {
    "model": "nvidia/Nemotron-3.5-Super-VL",
    "context_window_tokens": 1_000_000,
    "input_per_1m_usd": 0.30,
    "cached_input_per_1m_usd": 0.06,
    "output_per_1m_usd": 0.90,
    "image_tile_tokens": 1024,
}

TIMESTAMP_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\b")
LATENCY_RE = re.compile(r"(?i)(?:latency|duration|elapsed|p99|p95|took)[=_:\s]+(\d+(?:\.\d+)?)\s*(ms|s)\b")
HTTP_STATUS_RE = re.compile(r"\b(?:status[=:\s]+|HTTP/\d\.\d\s+)([45]\d{2})\b")
LEVEL_RE = re.compile(r"\b(FATAL|CRITICAL|ERROR|ERR|WARN|WARNING|OOMKilled|CrashLoopBackOff)\b", re.IGNORECASE)

KNOWN_SIGNATURES = [
    ("DB_POOL_EXHAUSTED", re.compile(r"(?i)connection pool|too many connections|timeout acquiring connection|pgbouncer|max_connections")),
    ("CUDA_OOM", re.compile(r"(?i)CUDA out of memory|OOMKilled|exit code 137|alloc_cuda|kv_cache")),
    ("AUTH_CLOCK_SKEW", re.compile(r"(?i)jwt.*(?:expired|not yet valid|nbf|iat)|clock skew|401 unauthorized|token signature")),
    ("UPSTREAM_503", re.compile(r"(?i)503 Service Unavailable|504 Gateway Timeout|upstream timed out|circuit breaker open")),
    ("DEADLOCK_OR_LOCK", re.compile(r"(?i)deadlock detected|lock wait timeout|could not obtain lock")),
]


@dataclass
class PreflightTelemetry:
    total_lines: int
    error_lines: int
    warn_lines: int
    http_error_counts: Dict[str, int]
    latency_samples_ms: List[float]
    p50_ms: Optional[float]
    p95_ms: Optional[float]
    p99_ms: Optional[float]
    max_ms: Optional[float]
    first_timestamp: Optional[str]
    last_timestamp: Optional[str]
    detected_signatures: List[str]
    top_error_excerpts: List[str]
    estimated_input_tokens: int
    estimated_output_tokens: int
    context_utilization_pct: float
    estimated_cost_usd: float
    estimated_cached_cost_usd: float

    def to_dict(self) -> dict:
        return {
            "total_lines": self.total_lines,
            "error_lines": self.error_lines,
            "warn_lines": self.warn_lines,
            "http_error_counts": self.http_error_counts,
            "latency_samples_ms": self.latency_samples_ms,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "p99_ms": self.p99_ms,
            "max_ms": self.max_ms,
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
            "detected_signatures": self.detected_signatures,
            "top_error_excerpts": self.top_error_excerpts,
            "estimated_input_tokens": self.estimated_input_tokens,
            "estimated_output_tokens": self.estimated_output_tokens,
            "context_utilization_pct": self.context_utilization_pct,
            "estimated_cost_usd": self.estimated_cost_usd,
            "estimated_cached_cost_usd": self.estimated_cached_cost_usd,
            "model_pricing": NEMOTRON_PRICING,
        }


def _percentile(sorted_vals: List[float], pct: float) -> Optional[float]:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(sorted_vals[lo], 2)
    frac = rank - lo
    return round(sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo]), 2)


def estimate_tokens_and_cost(
    text: str,
    has_image: bool = True,
    expected_output_tokens: int = 1200,
) -> Dict[str, float | int]:
    """Estimate Nebius Token Factory token budget and USD cost for Nemotron 3.5 Super VL."""
    text_tokens = max(1, math.ceil(len(text) / 4))
    system_overhead = 480
    image_tokens = NEMOTRON_PRICING["image_tile_tokens"] if has_image else 0
    input_tokens = text_tokens + system_overhead + image_tokens

    cost = (
        (input_tokens / 1_000_000) * NEMOTRON_PRICING["input_per_1m_usd"]
        + (expected_output_tokens / 1_000_000) * NEMOTRON_PRICING["output_per_1m_usd"]
    )
    cached_cost = (
        (input_tokens / 1_000_000) * NEMOTRON_PRICING["cached_input_per_1m_usd"]
        + (expected_output_tokens / 1_000_000) * NEMOTRON_PRICING["output_per_1m_usd"]
    )
    utilization = round((input_tokens / NEMOTRON_PRICING["context_window_tokens"]) * 100.0, 4)

    return {
        "input_tokens": input_tokens,
        "output_tokens": expected_output_tokens,
        "context_utilization_pct": utilization,
        "estimated_cost_usd": round(cost, 6),
        "estimated_cached_cost_usd": round(cached_cost, 6),
    }


def analyze_logs(
    text: str,
    has_image: bool = True,
    expected_output_tokens: int = 1200,
) -> PreflightTelemetry:
    """Parse raw or sanitized logs locally to extract deterministic incident signals."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    error_lines = 0
    warn_lines = 0
    http_errors: Dict[str, int] = {}
    latencies: List[float] = []
    timestamps: List[str] = []
    top_errors: List[str] = []

    for line in lines:
        ts_m = TIMESTAMP_RE.search(line)
        if ts_m:
            timestamps.append(ts_m.group(1))

        lvl_m = LEVEL_RE.search(line)
        if lvl_m:
            lvl = lvl_m.group(1).upper()
            if lvl in ("WARN", "WARNING"):
                warn_lines += 1
            else:
                error_lines += 1
                if len(top_errors) < 8:
                    top_errors.append(line.strip()[:220])

        for st_m in HTTP_STATUS_RE.finditer(line):
            code = st_m.group(1)
            http_errors[code] = http_errors.get(code, 0) + 1

        for lat_m in LATENCY_RE.finditer(line):
            val = float(lat_m.group(1))
            unit = lat_m.group(2).lower()
            if unit == "s":
                val *= 1000.0
            latencies.append(round(val, 2))

    detected: List[str] = []
    for sig_name, sig_re in KNOWN_SIGNATURES:
        if sig_re.search(text):
            detected.append(sig_name)

    sorted_lat = sorted(latencies)
    budget = estimate_tokens_and_cost(text, has_image=has_image, expected_output_tokens=expected_output_tokens)

    return PreflightTelemetry(
        total_lines=len(lines),
        error_lines=error_lines,
        warn_lines=warn_lines,
        http_error_counts=http_errors,
        latency_samples_ms=latencies,
        p50_ms=_percentile(sorted_lat, 50),
        p95_ms=_percentile(sorted_lat, 95),
        p99_ms=_percentile(sorted_lat, 99),
        max_ms=round(sorted_lat[-1], 2) if sorted_lat else None,
        first_timestamp=timestamps[0] if timestamps else None,
        last_timestamp=timestamps[-1] if timestamps else None,
        detected_signatures=detected,
        top_error_excerpts=top_errors,
        estimated_input_tokens=int(budget["input_tokens"]),
        estimated_output_tokens=int(budget["output_tokens"]),
        context_utilization_pct=float(budget["context_utilization_pct"]),
        estimated_cost_usd=float(budget["estimated_cost_usd"]),
        estimated_cached_cost_usd=float(budget["estimated_cached_cost_usd"]),
    )
