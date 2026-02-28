"""BrainXArk v0.13 – switch transport with proper key hold, configurable keys, and retry."""

from __future__ import annotations

import ctypes
import random
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

# ── Key maps ───────────────────────────────────────────────────────────

VK_MAP: Dict[str, int] = {
    "e": 0x45, "f": 0x46, "g": 0x47, "h": 0x48,
    "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
}

# Hardware scan codes (keyboard-layout independent)
SCAN_MAP: Dict[str, int] = {
    "e": 0x12, "f": 0x21, "g": 0x22, "h": 0x23,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05,
}

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class INPUTUNION(ctypes.Union):
    _fields_ = [
        ("ki", KEYBDINPUT),
        ("mi", MOUSEINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", INPUTUNION),
    ]


_SEND_INPUT: Optional[Callable] = None
if hasattr(ctypes, "windll"):
    try:
        _SEND_INPUT = ctypes.windll.user32.SendInput
        _SEND_INPUT.argtypes = [ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int]
        _SEND_INPUT.restype = ctypes.c_uint
    except Exception:
        _SEND_INPUT = None


_KEY_LOCK = threading.Lock()


@dataclass(frozen=True)
class SwitchResult:
    ok: bool
    method: str          # "botcontroller" | "keyboard" | "none"
    message: str
    confirmed: bool = False   # NEW: True only if BotController acknowledged


class SwitchTransport:
    def __init__(
        self,
        bot_controller: Optional[Callable] = None,
        diagnostics: Any = None,
        config: Any = None,
    ) -> None:
        self._bot_controller = bot_controller
        self._diag = diagnostics
        self._cfg = config

        # Defaults (overridden by config if provided)
        self._key_repeats = 1
        self._hold_ms = 55
        self._gap_ms = 35
        self._use_scancodes = False
        self._key_ark = "e"
        self._key_brain = "f"
        self._retry_count = 2
        self._retry_interval = 0.3

        if config is not None:
            self._key_repeats = max(1, getattr(config, "key_repeats", 1))
            self._hold_ms = max(0, getattr(config, "key_hold_ms", 55))
            self._gap_ms = max(0, getattr(config, "key_gap_ms", 35))
            self._use_scancodes = bool(getattr(config, "key_use_scancodes", False))
            self._key_ark = getattr(config, "key_ark", "e")
            self._key_brain = getattr(config, "key_brain", "f")
            self._retry_count = max(0, getattr(config, "switch_retry_count", 2))
            self._retry_interval = max(0.05, getattr(config, "switch_retry_interval_sec", 0.3))

        # Track last successful method for diagnostics
        self.last_successful_method: Optional[str] = None

    # ── Public API ─────────────────────────────────────────────────────

    def enable(
        self,
        botname: str,
        source: str = "plugin_brainxark",
        role: str = "brain",
    ) -> SwitchResult:
        target_bot = str(botname).strip()
        if not target_bot:
            return SwitchResult(False, "none", "empty bot target")

        role_norm = str(role).strip().lower()
        if role_norm not in {"brain", "ark"}:
            return SwitchResult(False, "none", f"invalid role {role}")

        # ── Try BotController first ────────────────────────────────────
        bc_error: Optional[Exception] = None
        if self._bot_controller is not None:
            try:
                resp = self._bot_controller("enable", botname=target_bot, source=source)
                self.last_successful_method = "botcontroller"
                # If BotController returns something truthy, consider it confirmed
                confirmed = bool(resp) if resp is not None else True
                return SwitchResult(
                    True, "botcontroller",
                    f"enabled {target_bot} via BotController",
                    confirmed=confirmed,
                )
            except Exception as exc:
                bc_error = exc

        # ── Keyboard fallback with retry + jitter ──────────────────────
        key = self._key_ark if role_norm == "ark" else self._key_brain
        attempts = max(1, self._retry_count)

        for attempt in range(attempts):
            pressed, reason = self._press_key_held(key)
            if pressed:
                self.last_successful_method = "keyboard"
                msg = f"sent key '{key}' for {target_bot} via {reason}"
                if bc_error is not None:
                    msg = f"BotController failed ({bc_error}); fallback {msg}"
                if attempt > 0:
                    msg += f" (attempt {attempt + 1})"
                return SwitchResult(True, "keyboard", msg, confirmed=False)

            # Jittered wait before retry
            if attempt < attempts - 1:
                jitter = random.uniform(0.0, self._retry_interval * 0.3)
                time.sleep(self._retry_interval + jitter)

        # All attempts failed
        if bc_error is not None:
            return SwitchResult(
                False, "none",
                f"BotController failed ({bc_error}); key fallback failed after {attempts} attempts",
            )
        return SwitchResult(
            False, "none",
            f"no BotController; key fallback failed after {attempts} attempts",
        )

    # ── Key press: proper HOLD (down → sleep → up) ────────────────────

    def _press_key_held(self, key: str) -> Tuple[bool, str]:
        """Send key-down, sleep hold_ms, then key-up.  Repeat as configured."""
        if not _KEY_LOCK.acquire(blocking=False):
            return False, "key_lock_busy"

        try:
            last_reason = "unknown"
            for i in range(self._key_repeats):
                ok, reason = self._send_key_down(key)
                if not ok:
                    return False, reason

                if self._hold_ms > 0:
                    time.sleep(self._hold_ms / 1000.0)

                ok_up, reason_up = self._send_key_up(key)
                if not ok_up:
                    return False, reason_up

                last_reason = reason

                if i < self._key_repeats - 1 and self._gap_ms > 0:
                    time.sleep(self._gap_ms / 1000.0)

            return True, last_reason
        finally:
            _KEY_LOCK.release()

    # ── Low-level SendInput helpers ────────────────────────────────────

    def _make_key_input(self, key: str, up: bool = False) -> Optional[INPUT]:
        if self._use_scancodes:
            scan = SCAN_MAP.get(key.lower())
            if scan is None:
                return None
            flags = KEYEVENTF_SCANCODE
            if up:
                flags |= KEYEVENTF_KEYUP
            return INPUT(
                type=INPUT_KEYBOARD,
                union=INPUTUNION(ki=KEYBDINPUT(wVk=0, wScan=scan, dwFlags=flags)),
            )
        else:
            vk = VK_MAP.get(key.lower())
            if vk is None:
                return None
            flags = KEYEVENTF_KEYUP if up else 0
            return INPUT(
                type=INPUT_KEYBOARD,
                union=INPUTUNION(ki=KEYBDINPUT(wVk=vk, dwFlags=flags)),
            )

    def _send_single_event(self, key: str, up: bool) -> Tuple[bool, str]:
        if _SEND_INPUT is None:
            return False, "sendinput_unavailable"

        inp = self._make_key_input(key, up=up)
        if inp is None:
            return False, f"invalid_key:{key}"

        arr = (INPUT * 1)(inp)
        ptr = ctypes.cast(arr, ctypes.POINTER(INPUT))
        try:
            sent = _SEND_INPUT(1, ptr, ctypes.sizeof(INPUT))
        except Exception as exc:
            return False, f"sendinput_exception:{exc}"

        if sent != 1:
            return False, f"sendinput_partial:{sent}"
        mode = "scancode" if self._use_scancodes else "vk"
        return True, f"sendinput_{mode}"

    def _send_key_down(self, key: str) -> Tuple[bool, str]:
        return self._send_single_event(key, up=False)

    def _send_key_up(self, key: str) -> Tuple[bool, str]:
        return self._send_single_event(key, up=True)
