"""BrainXArk v0.15 – possession state machine with 6 states and scramble detection."""

from __future__ import annotations

from typing import Any

# ── Possession states ────────────────────────────────────────────────

class PossessionState:
    SECURE = "SECURE"           # confident control
    LOOSE = "LOOSE"             # us-favored but vulnerable
    CONTESTED = "CONTESTED"     # multiple players near ball
    NEUTRAL = "NEUTRAL"         # no clear owner
    OPPONENT = "OPPONENT"       # they have it
    SCRAMBLE = "SCRAMBLE"       # chaotic rapid changes


# ── Possession tracker ───────────────────────────────────────────────

class PossessionTracker:
    """Finite-state machine that classifies possession from composite signals.

    Inputs per tick:
      - touch_ownership: who last touched ("self"/"teammate"/"opponent"/"contested"/"none")
      - touch_confidence: 0-1 quality of last touch detection
      - distance_to_ball: our distance
      - nearest_opp_eta: how soon nearest opponent can reach ball
      - threat_level: overall opponent threat (0-1)
      - air_touches: our air touches in current sequence
      - teammate_possession: True if teammate has the ball
      - ball_speed_toward_own: speed toward our net
    """

    def __init__(
        self,
        config: Any = None,
        secure_confidence: float = 0.70,
        scramble_timeout_sec: float = 0.8,
    ) -> None:
        self._state: str = PossessionState.NEUTRAL
        self._state_enter_time: float = 0.0
        self._state_duration: float = 0.0
        self._transition_count: int = 0
        self._transition_window_start: float = 0.0
        self._prev_state: str = PossessionState.NEUTRAL

        # Config overrides
        self._secure_confidence = secure_confidence
        self._scramble_timeout = scramble_timeout_sec
        if config is not None:
            self._secure_confidence = getattr(config, "possession_secure_confidence", secure_confidence)
            self._scramble_timeout = getattr(config, "possession_scramble_timeout_sec", scramble_timeout_sec)

        # Trend tracking (last 5 state changes)
        self._recent_states: list = []  # [(time, state), ...]

    # ── Public API ────────────────────────────────────────────────────

    def update(
        self,
        now: float,
        touch_ownership: str,
        touch_confidence: float,
        distance_to_ball: float,
        nearest_opp_eta: float,
        threat_level: float,
        air_touches: int,
        teammate_possession: bool,
        ball_speed_toward_own: float = 0.0,
    ) -> str:
        """Update possession state. Returns current state string."""
        prev = self._state

        # ── Classify new state ───────────────────────────────────────
        new_state = self._classify(
            touch_ownership, touch_confidence, distance_to_ball,
            nearest_opp_eta, threat_level, air_touches,
            teammate_possession, ball_speed_toward_own,
        )

        # ── Scramble detection: too many transitions in short window ──
        if new_state != prev:
            self._transition_count += 1
            if self._transition_count == 1:
                self._transition_window_start = now

        # Reset transition count if window has expired
        if now - self._transition_window_start > 1.0:
            self._transition_count = 0
            self._transition_window_start = now

        if self._transition_count >= 3:
            new_state = PossessionState.SCRAMBLE

        # ── Scramble stickiness: don't leave too quickly ─────────────
        if self._state == PossessionState.SCRAMBLE:
            self._state_duration = now - self._state_enter_time
            if self._state_duration < self._scramble_timeout:
                new_state = PossessionState.SCRAMBLE

        # ── Apply state transition ───────────────────────────────────
        if new_state != self._state:
            self._prev_state = self._state
            self._state = new_state
            self._state_enter_time = now
            self._state_duration = 0.0
            self._transition_count = 0
            self._recent_states.append((now, new_state))
            if len(self._recent_states) > 5:
                self._recent_states = self._recent_states[-5:]
        else:
            self._state_duration = now - self._state_enter_time

        return self._state

    # ── Classification logic ─────────────────────────────────────────

    def _classify(
        self,
        touch_ownership: str,
        touch_confidence: float,
        distance_to_ball: float,
        nearest_opp_eta: float,
        threat_level: float,
        air_touches: int,
        teammate_possession: bool,
        ball_speed_toward_own: float,
    ) -> str:
        # Secure: we definitively have the ball
        if (touch_ownership == "self"
                and touch_confidence > self._secure_confidence
                and nearest_opp_eta > 0.8):
            return PossessionState.SECURE

        # Loose: we touched it but opponent is close
        if touch_ownership == "self" and touch_confidence > 0.40:
            return PossessionState.LOOSE

        # Teammate has it
        if teammate_possession:
            return PossessionState.LOOSE

        # Contested: both sides near the ball
        if (touch_ownership == "contested"
                or (distance_to_ball < 500 and nearest_opp_eta < 0.5)):
            return PossessionState.CONTESTED

        # Opponent has it
        if (touch_ownership == "opponent"
                or (nearest_opp_eta < 0.3 and threat_level > 0.6)):
            return PossessionState.OPPONENT

        # Ball moving fast toward our net with no clear owner
        if ball_speed_toward_own > 1000.0 and touch_ownership == "none":
            return PossessionState.OPPONENT

        return PossessionState.NEUTRAL

    # ── Query properties ─────────────────────────────────────────────

    @property
    def state(self) -> str:
        return self._state

    @property
    def allows_handoff(self) -> bool:
        """True if possession is stable enough for a handoff attempt."""
        return self._state in (PossessionState.SECURE, PossessionState.LOOSE)

    @property
    def should_suppress_abort(self) -> bool:
        """True during SCRAMBLE — don't abort active Ark, let it finish."""
        return self._state == PossessionState.SCRAMBLE

    @property
    def possession_trend(self) -> str:
        """'gaining' | 'losing' | 'stable' based on recent transitions."""
        if len(self._recent_states) < 2:
            return "stable"

        state_values = {
            PossessionState.SECURE: 5,
            PossessionState.LOOSE: 4,
            PossessionState.NEUTRAL: 3,
            PossessionState.CONTESTED: 2,
            PossessionState.SCRAMBLE: 1,
            PossessionState.OPPONENT: 0,
        }

        recent = [state_values.get(s[1], 3) for s in self._recent_states[-3:]]
        if len(recent) >= 2:
            if recent[-1] > recent[0]:
                return "gaining"
            elif recent[-1] < recent[0]:
                return "losing"
        return "stable"

    @property
    def state_duration(self) -> float:
        return self._state_duration

    def reset(self) -> None:
        self._state = PossessionState.NEUTRAL
        self._state_enter_time = 0.0
        self._state_duration = 0.0
        self._transition_count = 0
        self._prev_state = PossessionState.NEUTRAL
        self._recent_states.clear()
