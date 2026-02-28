"""BrainXArk v0.13 – diagnostics with per-tag cooldowns, ring buffer, and counters."""

from __future__ import annotations

import collections
import time
from typing import Any, Callable, Deque, Dict, Optional


def _as_logger(fn: Callable[..., Any]) -> Callable[[str], None]:
    def _logger(msg: str) -> None:
        fn(msg)
    return _logger


def make_logger_callable(obj: object) -> Optional[Callable[[str], None]]:
    if obj is None:
        return None
    if callable(obj):
        return _as_logger(obj)
    for attr in ("log", "write", "info"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            return _as_logger(fn)
    return None


class Diagnostics:
    def __init__(
        self,
        logger: object = None,
        debug_enabled: bool = True,
        cooldown_sec: float = 0.25,
        repeat_limit: int = 5,
        ring_buffer_size: int = 200,
    ) -> None:
        self._logger = make_logger_callable(logger)
        self._debug_enabled = bool(debug_enabled)
        self._default_cooldown_sec = float(cooldown_sec)
        self._repeat_limit = int(repeat_limit)

        # Per-tag state  (tag → {last_time, last_msg, repeat_count})
        self._tag_state: Dict[str, Dict[str, Any]] = {}

        # Ring buffer of recent decisions/events
        self._ring: Deque[str] = collections.deque(maxlen=ring_buffer_size)

        # Counters
        self.counters: Dict[str, int] = collections.defaultdict(int)

    # ── Internal emit ──────────────────────────────────────────────────

    def _emit(self, tag: str, message: str, force: bool = False) -> None:
        now = time.time()
        full = f"{tag} {message}"

        # Record in ring buffer regardless of suppression
        self._ring.append(f"{now:.3f} {full}")

        if not force:
            state = self._tag_state.get(tag)
            if state is None:
                state = {"last_time": 0.0, "last_msg": None, "repeat_count": 0}
                self._tag_state[tag] = state

            if now - state["last_time"] < self._default_cooldown_sec:
                return

            if full == state["last_msg"]:
                state["repeat_count"] += 1
                if state["repeat_count"] > self._repeat_limit:
                    return
            else:
                state["repeat_count"] = 0

            state["last_time"] = now
            state["last_msg"] = full

        if self._logger:
            try:
                self._logger(full)
                return
            except Exception:
                pass
        print(full)

    # ── Public log methods ─────────────────────────────────────────────

    def info(self, message: str, force: bool = False) -> None:
        self._emit("{white}[INFO]", message, force=force)

    def warn(self, message: str, force: bool = False) -> None:
        self._emit("{yellow}[WARN]", message, force=force)

    def switch(self, message: str, force: bool = False) -> None:
        self._emit("{green}[SWITCH]", message, force=force)

    def debug(self, message: str, force: bool = False) -> None:
        if self._debug_enabled:
            self._emit("{gray}[DEBUG]", message, force=force)

    def abort(self, message: str, force: bool = False) -> None:
        self._emit("{red}[ABORT]", message, force=force)

    def comms(self, message: str) -> None:
        """Teammate callout — always prints (no cooldown suppression)."""
        self._emit("{cyan}[COMMS]", message, force=True)

    # ── Counters ───────────────────────────────────────────────────────

    def count(self, key: str, delta: int = 1) -> None:
        self.counters[key] += delta

    # ── Match-end telemetry ────────────────────────────────────────────

    def dump_match_summary(self) -> None:
        """Emit a lightweight summary of counters at match end."""
        lines = ["=== BrainXArk match summary ==="]
        for k in sorted(self.counters):
            lines.append(f"  {k}: {self.counters[k]}")
        lines.append("=== end summary ===")
        for line in lines:
            self._emit("{white}[SUMMARY]", line, force=True)

    def get_recent_ring(self, n: int = 20) -> list[str]:
        """Return last *n* ring-buffer entries (most recent last)."""
        entries = list(self._ring)
        return entries[-n:]

    def reset_counters(self) -> None:
        self.counters.clear()
