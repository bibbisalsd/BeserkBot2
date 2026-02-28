"""BrainXArk v0.15 – switch latency tracker with EWMA, Welford variance, percentiles, and per-method stats."""

from __future__ import annotations

import collections
import math
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional


@dataclass
class LatencyRecord:
    """Single measured switch latency event."""
    request_time: float
    confirm_time: float
    first_stable_time: Optional[float] = None   # first tick where Ark had control
    method: str = "unknown"                       # "botcontroller" | "keyboard"


class SwitchLatencyTracker:
    """Track and predict switch latency using EWMA (exponentially weighted moving average).

    Two latencies are tracked:
      1. confirm_latency: request → confirmed (transport-level)
      2. settle_latency: confirmed → first stable Ark movement/touch

    The combined `switch_lead_sec` is the recommended advance time for firing a switch
    before the predicted contact so Ark is active when the touch happens.

    v0.15 additions:
      - Welford's online variance for stddev / jitter tracking
      - Rolling percentile windows (p90 confirm, p75 settle)
      - Per-method latency stats
      - Intent-specific lead time computation
      - Stability / jitter ratio properties
    """

    def __init__(
        self,
        alpha: float = 0.25,
        max_records: int = 30,
        default_confirm_ms: float = 120.0,
        default_settle_ms: float = 80.0,
        safety_margin_ms: float = 30.0,
        intent_margin_ms: float = 20.0,
        variance_aware: bool = True,
    ) -> None:
        self._alpha = max(0.01, min(1.0, alpha))
        self._records: Deque[LatencyRecord] = collections.deque(maxlen=max_records)

        # EWMA state (in seconds)
        self._ewma_confirm: float = default_confirm_ms / 1000.0
        self._ewma_settle: float = default_settle_ms / 1000.0
        self._safety_margin: float = safety_margin_ms / 1000.0
        self._intent_margin: float = intent_margin_ms / 1000.0
        self._variance_aware: bool = variance_aware

        self._confirm_count: int = 0
        self._settle_count: int = 0

        # In-flight measurement state
        self._pending_request_time: Optional[float] = None
        self._pending_confirm_time: Optional[float] = None
        self._pending_method: str = "unknown"

        # ── v0.15: Welford's online variance (confirm) ──────────────
        self._confirm_m2: float = 0.0
        self._confirm_var: float = 0.0

        # ── v0.15: Welford's online variance (settle) ───────────────
        self._settle_m2: float = 0.0
        self._settle_var: float = 0.0

        # ── v0.15: Rolling window for percentiles (last 20 samples) ─
        self._confirm_samples: Deque[float] = collections.deque(maxlen=20)
        self._settle_samples: Deque[float] = collections.deque(maxlen=20)

        # ── v0.15: Per-method stats (last 20 each) ──────────────────
        self._method_confirm: Dict[str, List[float]] = {}
        self._method_settle: Dict[str, List[float]] = {}

    # ── Recording API ──────────────────────────────────────────────────

    def on_switch_requested(self, now: float) -> None:
        """Call when a switch request is sent."""
        self._pending_request_time = now
        self._pending_confirm_time = None

    def on_switch_confirmed(self, now: float, method: str = "unknown") -> None:
        """Call when the switch is confirmed (transport-level)."""
        if self._pending_request_time is None:
            return
        self._pending_confirm_time = now
        self._pending_method = method

        latency = now - self._pending_request_time
        self._confirm_count += 1

        # EWMA update
        self._ewma_confirm = self._alpha * latency + (1.0 - self._alpha) * self._ewma_confirm

        # Welford's online variance update
        if self._confirm_count >= 2:
            delta = latency - self._ewma_confirm
            self._confirm_m2 += delta * (latency - self._ewma_confirm)
            self._confirm_var = self._confirm_m2 / self._confirm_count

        # Rolling percentile window
        self._confirm_samples.append(latency)

        # Per-method tracking
        method_key = method if method else "unknown"
        if method_key not in self._method_confirm:
            self._method_confirm[method_key] = []
        self._method_confirm[method_key].append(latency)
        if len(self._method_confirm[method_key]) > 20:
            self._method_confirm[method_key] = self._method_confirm[method_key][-20:]

    def on_ark_settled(self, now: float) -> None:
        """Call when Ark produces its first stable movement/touch after switch.

        This completes the full latency measurement cycle.
        """
        if self._pending_confirm_time is None or self._pending_request_time is None:
            return

        settle = now - self._pending_confirm_time
        method = self._pending_method
        self._settle_count += 1

        # EWMA update
        self._ewma_settle = self._alpha * settle + (1.0 - self._alpha) * self._ewma_settle

        # Welford's online variance update
        if self._settle_count >= 2:
            delta = settle - self._ewma_settle
            self._settle_m2 += delta * (settle - self._ewma_settle)
            self._settle_var = self._settle_m2 / self._settle_count

        # Rolling percentile window
        self._settle_samples.append(settle)

        # Per-method tracking
        method_key = method if method else "unknown"
        if method_key not in self._method_settle:
            self._method_settle[method_key] = []
        self._method_settle[method_key].append(settle)
        if len(self._method_settle[method_key]) > 20:
            self._method_settle[method_key] = self._method_settle[method_key][-20:]

        self._records.append(LatencyRecord(
            request_time=self._pending_request_time,
            confirm_time=self._pending_confirm_time,
            first_stable_time=now,
            method=method,
        ))

        # Reset in-flight state
        self._pending_request_time = None
        self._pending_confirm_time = None

    # ── Query API ──────────────────────────────────────────────────────

    @property
    def avg_confirm_latency(self) -> float:
        """EWMA of request → confirm latency in seconds."""
        return self._ewma_confirm

    @property
    def avg_settle_latency(self) -> float:
        """EWMA of confirm → first stable Ark action in seconds."""
        return self._ewma_settle

    # ── v0.15: Variance / stddev properties ──────────────────────────

    @property
    def confirm_stddev(self) -> float:
        """Standard deviation of confirm latency."""
        return math.sqrt(max(0.0, self._confirm_var))

    @property
    def settle_stddev(self) -> float:
        """Standard deviation of settle latency."""
        return math.sqrt(max(0.0, self._settle_var))

    @property
    def jitter_ratio(self) -> float:
        """Coefficient of variation for confirm latency (stddev / mean).

        > 0.5 means switch transport is unreliable.
        """
        if self._ewma_confirm < 0.001:
            return 0.0
        return self.confirm_stddev / self._ewma_confirm

    @property
    def is_stable(self) -> bool:
        """True if last 5 confirms are within 1 stddev of mean."""
        if len(self._confirm_samples) < 5:
            return True  # not enough data, assume stable
        last5 = list(self._confirm_samples)[-5:]
        sd = self.confirm_stddev
        if sd < 0.001:
            return True
        return all(abs(s - self._ewma_confirm) <= sd for s in last5)

    # ── v0.15: Percentile properties ─────────────────────────────────

    @property
    def p90_confirm(self) -> float:
        """90th percentile of confirm latency."""
        if len(self._confirm_samples) < 3:
            return self._ewma_confirm * 1.3
        s = sorted(self._confirm_samples)
        idx = int(len(s) * 0.9)
        return s[min(idx, len(s) - 1)]

    @property
    def p75_settle(self) -> float:
        """75th percentile of settle latency."""
        if len(self._settle_samples) < 3:
            return self._ewma_settle * 1.15
        s = sorted(self._settle_samples)
        idx = int(len(s) * 0.75)
        return s[min(idx, len(s) - 1)]

    # ── Lead time ────────────────────────────────────────────────────

    @property
    def switch_lead_sec(self) -> float:
        """Recommended advance time: switch this many seconds before predicted contact.

        v0.15: When variance-aware, uses p90 confirm + p75 settle + intent margin + safety.
        Falls back to EWMA-only when variance_aware is disabled.
        """
        if not self._variance_aware:
            return self._ewma_confirm + self._ewma_settle + self._safety_margin
        # Variance-aware: use tail percentiles for more conservative timing
        base = self.p90_confirm + self.p75_settle + self._intent_margin + self._safety_margin
        # If jitter is very high, add extra padding
        if self.jitter_ratio > 0.5:
            base += self.confirm_stddev * 0.5
        return base

    def switch_lead_for_intent(self, intent: str) -> float:
        """Intent-specific lead time.

        Different intents need different timing precision:
        - SHOT: tight window, low margin
        - PASS: moderate margin for teammate sync
        - CONTROL: minimal margin
        - EMERGENCY_CLEAR: zero extra margin, fire immediately
        """
        intent_margins: Dict[str, float] = {
            "SHOT": 0.02,
            "PASS": 0.04,
            "CONTROL": 0.01,
            "EMERGENCY_CLEAR": 0.0,
        }
        margin = intent_margins.get(intent, 0.02)
        return self.p90_confirm + self.p75_settle + margin + self._safety_margin

    # ── Per-method stats ─────────────────────────────────────────────

    def method_avg_confirm(self, method: str) -> float:
        """Average confirm latency for a specific switch method."""
        samples = self._method_confirm.get(method, [])
        if not samples:
            return self._ewma_confirm
        return sum(samples) / len(samples)

    def method_avg_settle(self, method: str) -> float:
        """Average settle latency for a specific switch method."""
        samples = self._method_settle.get(method, [])
        if not samples:
            return self._ewma_settle
        return sum(samples) / len(samples)

    # ── General queries ──────────────────────────────────────────────

    @property
    def has_data(self) -> bool:
        return self._confirm_count >= 2

    @property
    def total_records(self) -> int:
        return len(self._records)

    def summary(self) -> str:
        parts = [
            f"latency: confirm={self._ewma_confirm * 1000:.0f}ms",
            f"settle={self._ewma_settle * 1000:.0f}ms",
            f"lead={self.switch_lead_sec * 1000:.0f}ms",
            f"(n={self._confirm_count}/{self._settle_count})",
        ]
        if self._variance_aware and self._confirm_count >= 3:
            parts.append(f"σ_confirm={self.confirm_stddev * 1000:.0f}ms")
            parts.append(f"p90={self.p90_confirm * 1000:.0f}ms")
            parts.append(f"jitter={self.jitter_ratio:.2f}")
            parts.append("stable" if self.is_stable else "unstable")
        # Per-method breakdown
        for m in sorted(self._method_confirm.keys()):
            avg = self.method_avg_confirm(m)
            n = len(self._method_confirm[m])
            parts.append(f"{m}={avg * 1000:.0f}ms(n={n})")
        return " ".join(parts)

    def reset(self) -> None:
        self._records.clear()
        self._confirm_count = 0
        self._settle_count = 0
        self._pending_request_time = None
        self._pending_confirm_time = None
        self._confirm_m2 = 0.0
        self._confirm_var = 0.0
        self._settle_m2 = 0.0
        self._settle_var = 0.0
        self._confirm_samples.clear()
        self._settle_samples.clear()
        self._method_confirm.clear()
        self._method_settle.clear()
