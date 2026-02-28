"""BrainXArk v0.15 – teammate comms / callout system.

Generates human-style 2v2 callouts from game state transitions.  All callouts
are logged via the diagnostics system with a ``[COMMS]`` tag so they appear in
the console alongside other debug output, making the log read like a voice-comm
stream.

Design:
  - **State-change driven**: only fires when a relevant state *transitions*, not
    every tick.  Prevents spam.
  - **Per-callout-type cooldown**: independent cooldowns so ``"I got it!"`` and
    ``"Watch counter!"`` can fire close together.
  - **Deduplication**: same callout won't repeat within 2 s.
  - **Natural variety**: 2–3 variants per callout, randomly selected.
"""

from __future__ import annotations

import random
import time
from typing import Any

# ── Callout variant pools ─────────────────────────────────────────────

_CALLOUTS: dict[str, list[str]] = {
    # Role transitions
    "role_first":         ['"I got it!"', '"Going for it!"', '"I\'m first!"'],
    "role_second":        ['"I\'m second!"', '"Behind you!"', '"Rotating back!"'],
    "role_last":          ['"Last back!"', '"I\'m last!"', '"Covering!"'],
    "role_recovery":      ['"Recovering!"', '"Getting back!"', '"Need a sec!"'],

    # Handoff intent
    "intent_shot":        ['"Shooting!"', '"Going up!"', '"Taking the shot!"'],
    "intent_pass":        ['"Centering!"', '"Passing!"', '"Your ball soon!"'],
    "intent_emergency":   ['"Clearing!"', '"Need boost!"', '"Get it out!"'],
    "intent_control":     ['"Keeping control!"', '"Holding it!"'],

    # Possession changes
    "poss_secure":        ['"I have it!"', '"In control!"'],
    "poss_opponent":      ['"They have it!"', '"Challenging!"', '"Contesting!"'],
    "poss_scramble":      ['"Fifty!"', '"Watch the ball!"', '"Scramble!"'],
    "poss_loose":         ['"Ball\'s loose!"', '"No one has it!"'],

    # Teammate state
    "tm_recovering":      ['"Take your time!"', '"No rush!"'],
    "tm_has_possession":  ['"All yours!"', '"Your ball!"'],
    "tm_open":            ['"I\'m open!"', '"Pass to me!"'],

    # Opponent warnings
    "counter_risk":       ['"Watch counter!"', '"Stay back!"', '"Don\'t overcommit!"'],
    "demo_warning":       ['"Bump incoming!"', '"Watch the demo!"'],

    # Defender formation reads
    "both_forward":       ['"Both up! Shoot!"', '"They\'re forward, go!"'],
    "both_deep":          ['"Both back, patience!"', '"They\'re deep, work it!"'],

    # Kickoff outcomes
    "kick_lost_net":      ['"Save it!"', '"Ball\'s coming back!"'],
    "kick_won_clean":     ['"We won the kick!"', '"Good kickoff!"'],

    # Mode switches
    "ark_active":         ['"Ark active!"', '"Going aerial!"'],
    "abort_to_brain":     ['"Coming down!"', '"Back to ground!"'],

    # Score / game state
    "overtime":           ['"OT, don\'t overcommit!"', '"Overtime, play smart!"'],
    "winning_big":        ['"We\'re up, play safe!"', '"Comfortable lead!"'],
    "losing_big":         ['"Need goals, send it!"', '"All in!"'],
}


def _pick(key: str) -> str:
    """Return a random callout variant for the given key."""
    variants = _CALLOUTS.get(key, [f'"{key}"'])
    return random.choice(variants)


# ── TeamComms class ───────────────────────────────────────────────────

class TeamComms:
    """Generates human-style 2v2 callouts from game state transitions."""

    def __init__(self, diagnostics: Any) -> None:
        self.diag = diagnostics
        self._prev: dict[str, Any] = {}        # previous tick state for change detection
        self._cooldowns: dict[str, float] = {}  # callout_key → last fire time
        self._last_callout: str = ""
        self._last_callout_time: float = 0.0
        self._global_cooldown: float = 0.25     # min time between any two callouts

    def update(self, now: float, ctx: Any) -> None:
        """Call once per tick after TickContext is built.  Emits callouts on state changes."""
        now = time.time()  # wall clock for stable cooldowns (immune to game-time switching)

        # Global rate limiter
        if (now - self._last_callout_time) < self._global_cooldown:
            return

        # ── Role transitions ──────────────────────────────────────
        role = getattr(ctx, "role", None)
        if role is not None:
            role_val = getattr(role, "role", None)
            prev_role = self._prev.get("role")
            if role_val != prev_role and role_val is not None:
                role_lower = str(role_val).lower()
                if "first" in role_lower or "press" in role_lower:
                    self._emit(now, "role_first", f"(role→{role_val})")
                elif "recover" in role_lower:
                    self._emit(now, "role_recovery", f"(role→{role_val})")
                elif "second" in role_lower or "support" in role_lower or "cover" in role_lower:
                    self._emit(now, "role_second", f"(role→{role_val})")
                elif "last" in role_lower or "emergency" in role_lower:
                    self._emit(now, "role_last", f"(role→{role_val})")
            self._prev["role"] = role_val

        # ── Handoff intent ────────────────────────────────────────
        hp = getattr(ctx, "handoff_plan", None)
        if hp is not None:
            intent = getattr(hp, "intent", "NONE")
            prev_intent = self._prev.get("intent")
            if intent != prev_intent and intent not in ("NONE", "ABORT"):
                if intent == "SHOT":
                    self._emit(now, "intent_shot", f"(intent={intent})")
                elif intent == "PASS":
                    self._emit(now, "intent_pass", f"(intent={intent})")
                elif intent == "EMERGENCY_CLEAR":
                    self._emit(now, "intent_emergency", f"(intent={intent})")
                elif intent == "CONTROL":
                    self._emit(now, "intent_control", f"(intent={intent})", cooldown=3.0)
            self._prev["intent"] = intent

        # ── Possession changes ────────────────────────────────────
        poss = getattr(ctx, "possession_state", "NEUTRAL")
        prev_poss = self._prev.get("possession_state")
        if poss != prev_poss:
            if poss == "SECURE":
                self._emit(now, "poss_secure", f"(poss→{poss})")
            elif poss == "OPPONENT":
                self._emit(now, "poss_opponent", f"(poss→{poss})")
            elif poss in ("SCRAMBLE", "CONTESTED"):
                self._emit(now, "poss_scramble", f"(poss→{poss})")
            elif poss == "LOOSE":
                self._emit(now, "poss_loose", f"(poss→{poss})", cooldown=2.0)
        self._prev["possession_state"] = poss

        # ── Teammate state ────────────────────────────────────────
        tm = getattr(ctx, "teammate", None)
        if tm is not None:
            tm_recovering = getattr(tm, "tm_recovering", False)
            prev_tm_rec = self._prev.get("tm_recovering", False)
            if tm_recovering and not prev_tm_rec:
                self._emit(now, "tm_recovering", "(tm recovering)", cooldown=3.0)
            self._prev["tm_recovering"] = tm_recovering

            tm_has_poss = getattr(tm, "has_possession", False)
            prev_tm_poss = self._prev.get("tm_has_possession", False)
            if tm_has_poss and not prev_tm_poss:
                self._emit(now, "tm_has_possession", "(tm poss)")
            self._prev["tm_has_possession"] = tm_has_poss

            receive_open = getattr(tm, "receive_window_open", False)
            prev_open = self._prev.get("receive_open", False)
            if receive_open and not prev_open:
                self._emit(now, "tm_open", "(receive window)", cooldown=2.0)
            self._prev["receive_open"] = receive_open

        # ── Counter risk ──────────────────────────────────────────
        if role is not None:
            counter_risk = getattr(role, "counter_risk", 0.0)
            prev_counter = self._prev.get("counter_risk", 0.0)
            if counter_risk > 0.6 and prev_counter <= 0.6:
                self._emit(now, "counter_risk", f"(risk={counter_risk:.2f})")
            self._prev["counter_risk"] = counter_risk

        # ── Demo warning ──────────────────────────────────────────
        opp = getattr(ctx, "opponent", None)
        if opp is not None:
            demo_warn = getattr(opp, "demo_warning", False)
            prev_demo = self._prev.get("demo_warning", False)
            if demo_warn and not prev_demo:
                self._emit(now, "demo_warning", "(opp demo)")
            self._prev["demo_warning"] = demo_warn

            # Defender formation
            formation = getattr(opp, "defender_formation", "unknown")
            prev_form = self._prev.get("formation", "unknown")
            if formation != prev_form:
                if formation == "both_forward":
                    self._emit(now, "both_forward", f"(form={formation})", cooldown=3.0)
                elif formation == "both_deep":
                    self._emit(now, "both_deep", f"(form={formation})", cooldown=3.0)
            self._prev["formation"] = formation

        # ── Mode switches ─────────────────────────────────────────
        mode = getattr(ctx, "current_mode", "Brainbot")
        prev_mode = self._prev.get("current_mode", "Brainbot")
        if mode != prev_mode:
            if mode == "Arkangel":
                self._emit(now, "ark_active", "(mode→Ark)")
            elif prev_mode == "Arkangel":
                self._emit(now, "abort_to_brain", "(mode→Brain)")
        self._prev["current_mode"] = mode

        # ── Score / game state ────────────────────────────────────
        is_ot = getattr(ctx, "is_overtime", False)
        prev_ot = self._prev.get("is_overtime", False)
        if is_ot and not prev_ot:
            self._emit(now, "overtime", "(OT start)", cooldown=5.0)
        self._prev["is_overtime"] = is_ot

        score_diff = getattr(ctx, "score_diff", 0)
        prev_diff = self._prev.get("score_diff", 0)
        if score_diff != prev_diff:
            if score_diff >= 2 and prev_diff < 2:
                self._emit(now, "winning_big", f"(diff={score_diff})", cooldown=8.0)
            elif score_diff <= -2 and prev_diff > -2:
                self._emit(now, "losing_big", f"(diff={score_diff})", cooldown=8.0)
        self._prev["score_diff"] = score_diff

    # ── Internal emit ─────────────────────────────────────────────

    def _emit(self, now: float, key: str, context: str = "", cooldown: float = 1.5) -> None:
        """Emit a callout if not cooled down for this type."""
        now = time.time()  # wall clock (consistent with update)
        last = self._cooldowns.get(key, 0.0)
        if (now - last) < cooldown:
            return

        callout = _pick(key)

        # Dedup: don't repeat exact same callout within 2s
        if callout == self._last_callout and (now - self._last_callout_time) < 2.0:
            return

        self._cooldowns[key] = now
        self._last_callout = callout
        self._last_callout_time = now

        msg = f"{callout} {context}" if context else callout
        self.diag.comms(msg)
