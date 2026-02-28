"""BrainXArk v0.15 – handoff planner: shot/pass intent, target selection, switch timing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Optional

try:
    from .geometry import (
        TargetScore,
        Vec3,
        estimate_next_touch_time,
        score_targets,
    )
    from .opponent_awareness import OpponentContext
    from .role_model import RoleState
    from .teammate_intent import TeammateIntent
except Exception:
    from geometry import (
        TargetScore,
        Vec3,
        estimate_next_touch_time,
        score_targets,
    )
    from opponent_awareness import OpponentContext
    from role_model import RoleState
    from teammate_intent import TeammateIntent


# ── Handoff intent enum ────────────────────────────────────────────────

class HandoffIntent:
    SHOT = "SHOT"
    PASS = "PASS"
    CONTROL = "CONTROL"           # keep ball alive, setup for next touch
    EMERGENCY_CLEAR = "EMERGENCY_CLEAR"  # v0.15: ball toward net, must clear
    ABORT = "ABORT"               # should not switch
    NONE = "NONE"                 # no decision yet


# ── Handoff plan result ────────────────────────────────────────────────

@dataclass(frozen=True)
class HandoffPlan:
    """Output of the handoff planner for the current tick."""
    intent: str = HandoffIntent.NONE
    target_type: str = "none"            # "far_post" | "near_post" | "backboard" | "slot_pass" | etc.
    target_point: Optional[Vec3] = None
    handoff_quality: float = 0.0         # 0..1 composite quality score
    time_to_next_touch: float = 9999.0   # estimated seconds until next contact
    recommended_switch_in: float = 9999.0  # seconds until switch should fire (<= 0 = now)
    shot_score: float = 0.0
    pass_score: float = 0.0
    control_score: float = 0.0
    best_target: Optional[TargetScore] = None
    reason: str = ""


# ── Setup touch classifier ─────────────────────────────────────────────

class SetupTouchType:
    SHOT_SETUP = "SHOT_SETUP"         # nudge toward shot lane
    PASS_SETUP = "PASS_SETUP"         # center / backboard for teammate
    NO_SWITCH_CONTROL = "NO_SWITCH"   # keep ball, don't hand off
    READY_TO_SWITCH = "READY"         # good to switch now


# ── Planner ────────────────────────────────────────────────────────────

class HandoffPlanner:
    """Decides what kind of play this should become and when to switch."""

    def __init__(self, config: Any) -> None:
        self.cfg = config

    def plan(
        self,
        car_pos: Vec3,
        car_vel: Vec3,
        car_fwd: Vec3,
        ball_pos: Vec3,
        ball_vel: Vec3,
        boost: float,
        game_team: int,
        switch_lead_sec: float,
        teammate: TeammateIntent,
        opponent: OpponentContext,
        role: RoleState,
        touch_confidence: float,
        air_touches: int,
        airborne_time: float,
        opp_positions: Optional[List[Vec3]] = None,
        tm_pos: Optional[Vec3] = None,
        tm_vel: Optional[Vec3] = None,
    ) -> HandoffPlan:
        """Evaluate the current state and return a handoff plan."""

        if opp_positions is None:
            opp_positions = []

        # ── Estimate next contact time ─────────────────────────────────
        t_next_touch, predicted_ball_at_touch, eta_confidence = estimate_next_touch_time(
            car_pos, car_vel, ball_pos, ball_vel, boost,
            horizon=0.6, steps=8,
        )

        # ── v0.15: Emergency clear detection ─────────────────────────────
        if game_team == 0:
            _ball_speed_toward_own = max(0.0, -ball_vel.y)
            _own_goal_y = -5120.0
        elif game_team == 1:
            _ball_speed_toward_own = max(0.0, ball_vel.y)
            _own_goal_y = 5120.0
        else:
            _ball_speed_toward_own = 0.0
            _own_goal_y = 0.0

        _ball_dist_own = abs(ball_pos.y - _own_goal_y)
        if _ball_speed_toward_own > 1200 and _ball_dist_own < 3500:
            return HandoffPlan(
                intent=HandoffIntent.EMERGENCY_CLEAR,
                handoff_quality=0.8,
                time_to_next_touch=t_next_touch,
                recommended_switch_in=0.0,  # fire immediately
                reason="emergency_clear:ball_toward_net",
            )

        # ── Score shot and pass targets ────────────────────────────────
        scored = score_targets(
            car_pos=car_pos,
            ball_pos=predicted_ball_at_touch,  # score against where ball WILL be
            game_team=game_team,
            opp_positions=opp_positions,
            tm_pos=tm_pos,
            tm_vel=tm_vel,
            shot_weight=getattr(self.cfg, "shot_lane_weight", 1.0),
            pass_weight=getattr(self.cfg, "pass_lane_weight", 0.8),
        )

        # ── v0.15: Defender-aware target bias ────────────────────────────
        rec_attack = getattr(opponent, "recommended_attack", "default")
        if rec_attack == "far_side":
            scored = [
                TargetScore(
                    target=ts.target, alignment=ts.alignment,
                    open_angle=ts.open_angle, lane_block=ts.lane_block,
                    composite=ts.composite * 1.25 if "far" in ts.target.name else ts.composite,
                )
                for ts in scored
            ]
            scored.sort(key=lambda s: s.composite, reverse=True)
        elif rec_attack == "cutback":
            scored = [
                TargetScore(
                    target=ts.target, alignment=ts.alignment,
                    open_angle=ts.open_angle, lane_block=ts.lane_block,
                    composite=ts.composite * 1.20 if ts.target.category == "pass" else ts.composite,
                )
                for ts in scored
            ]
            scored.sort(key=lambda s: s.composite, reverse=True)
        elif rec_attack == "immediate_shot":
            # Boost direct shot targets
            scored = [
                TargetScore(
                    target=ts.target, alignment=ts.alignment,
                    open_angle=ts.open_angle, lane_block=ts.lane_block,
                    composite=ts.composite * 1.15 if ts.target.category == "shot" and "post" in ts.target.name else ts.composite,
                )
                for ts in scored
            ]
            scored.sort(key=lambda s: s.composite, reverse=True)

        # ── Pick best shot and pass ────────────────────────────────────
        best_shot: Optional[TargetScore] = None
        best_pass: Optional[TargetScore] = None
        for ts in scored:
            if ts.target.category == "shot" and best_shot is None:
                best_shot = ts
            elif ts.target.category == "pass" and best_pass is None:
                best_pass = ts
            if best_shot and best_pass:
                break

        shot_score = best_shot.composite if best_shot else 0.0
        pass_score = best_pass.composite if best_pass else 0.0
        control_score = self._compute_control_score(
            touch_confidence, air_touches, airborne_time,
            opponent, role, teammate,
        )

        # ── Classify setup touch ───────────────────────────────────────
        setup_type = self._classify_setup(
            shot_score, pass_score, control_score,
            touch_confidence, opponent, teammate, role,
        )

        # ── Determine intent ───────────────────────────────────────────
        if setup_type == SetupTouchType.NO_SWITCH_CONTROL:
            return HandoffPlan(
                intent=HandoffIntent.CONTROL,
                handoff_quality=control_score,
                time_to_next_touch=t_next_touch,
                recommended_switch_in=9999.0,
                shot_score=shot_score,
                pass_score=pass_score,
                control_score=control_score,
                reason="no_switch_control",
            )

        # Should we abort? (hard conditions)
        if role.is_last_man and role.counter_risk > 0.6:
            return HandoffPlan(
                intent=HandoffIntent.ABORT,
                handoff_quality=0.0,
                time_to_next_touch=t_next_touch,
                reason="last_man_high_risk",
            )

        # ── Intent selection: shot vs pass vs control ──────────────────
        threshold_q = getattr(self.cfg, "handoff_quality_threshold", 0.30)

        # Pass preference check
        prefer_pass = False
        if best_pass is not None:
            # Prefer pass if shot lane is heavily contested
            if best_shot and best_shot.lane_block > 0.6 and best_pass.lane_block < 0.3:
                prefer_pass = True
            # Prefer pass if one_shadowing and tm is in good receiving position
            if opponent.one_shadowing and teammate.tm_facing_ball and teammate.tm_eta_to_ball < 1.5:
                prefer_pass = True
            # Prefer pass if teammate has strong ETA advantage
            min_eta_adv = getattr(self.cfg, "min_pass_teammate_eta_advantage", 0.4)
            if (tm_pos is not None
                    and teammate.tm_eta_to_ball < t_next_touch - min_eta_adv
                    and not teammate.tm_recovering):
                prefer_pass = True

        # v0.15: Kill "open but not receivable" passes
        if prefer_pass and hasattr(teammate, 'receive_window_open') and not teammate.receive_window_open:
            prefer_pass = False  # teammate can't actually receive
        if prefer_pass and hasattr(teammate, 'receive_angle_viable') and teammate.receive_angle_viable < 0.3:
            prefer_pass = False  # bad angle for receiving

        if prefer_pass and pass_score > threshold_q:
            intent = HandoffIntent.PASS
            chosen = best_pass
            quality = pass_score
        elif shot_score >= threshold_q and shot_score >= pass_score:
            intent = HandoffIntent.SHOT
            chosen = best_shot
            quality = shot_score
        elif pass_score >= threshold_q:
            intent = HandoffIntent.PASS
            chosen = best_pass
            quality = pass_score
        else:
            intent = HandoffIntent.CONTROL
            chosen = None
            quality = control_score

        # ── Switch timing: when should we fire? ────────────────────────
        # We want Ark to be active `switch_lead_sec` before the predicted contact
        recommended_switch_in = t_next_touch - switch_lead_sec

        # If we're already past the ideal switch time, clamp to 0 (fire now)
        if recommended_switch_in < 0.0:
            recommended_switch_in = 0.0

        target_type = chosen.target.name if chosen else "none"
        target_point = chosen.target.point if chosen else None

        return HandoffPlan(
            intent=intent,
            target_type=target_type,
            target_point=target_point,
            handoff_quality=quality,
            time_to_next_touch=t_next_touch,
            recommended_switch_in=recommended_switch_in,
            shot_score=shot_score,
            pass_score=pass_score,
            control_score=control_score,
            best_target=chosen,
            reason=f"{intent.lower()}:{target_type}" if chosen else f"{intent.lower()}:no_target",
        )

    # ── Control score (don't switch, keep ball alive) ──────────────────

    def _compute_control_score(
        self,
        touch_confidence: float,
        air_touches: int,
        airborne_time: float,
        opponent: OpponentContext,
        role: RoleState,
        teammate: TeammateIntent,
    ) -> float:
        """Score for "don't switch, Brain keeps control"."""
        score = 0.2  # base

        # Low touch confidence = keep controlling
        if touch_confidence < 0.5:
            score += 0.15

        # Opponent close = might be better to not commit Ark
        if opponent.nearest_opp_eta < 0.5:
            score += 0.15

        # High counter risk = don't commit
        if role.counter_risk > 0.5:
            score += 0.15

        # Teammate recovering = don't commit Ark
        if teammate.tm_recovering:
            score += 0.10

        # Already have multiple touches = setup is working, maybe one more touch needed
        if air_touches >= 2 and airborne_time > 0.5:
            score += 0.10

        return min(1.0, score)

    # ── Setup touch classifier ─────────────────────────────────────────

    def _classify_setup(
        self,
        shot_score: float,
        pass_score: float,
        control_score: float,
        touch_confidence: float,
        opponent: OpponentContext,
        teammate: TeammateIntent,
        role: RoleState,
    ) -> str:
        """Classify whether current touch should setup, switch, or hold."""

        # Hard no-switch conditions
        if opponent.nearest_opp_eta < 0.3 and opponent.threat_level > 0.7:
            return SetupTouchType.NO_SWITCH_CONTROL

        if role.is_last_man and not role.teammate_covering:
            return SetupTouchType.NO_SWITCH_CONTROL

        if teammate.tm_recovering and teammate.closer_and_approaching:
            return SetupTouchType.NO_SWITCH_CONTROL

        # Good shot lane available?
        threshold = getattr(self.cfg, "handoff_quality_threshold", 0.30)
        if shot_score > threshold and touch_confidence > 0.5:
            return SetupTouchType.READY_TO_SWITCH

        # Good pass lane available?
        if pass_score > threshold and touch_confidence > 0.5:
            return SetupTouchType.READY_TO_SWITCH

        # Neither lane is good enough yet
        if shot_score > pass_score and shot_score > 0.15:
            return SetupTouchType.SHOT_SETUP
        elif pass_score > 0.15:
            return SetupTouchType.PASS_SETUP

        return SetupTouchType.NO_SWITCH_CONTROL


# ── Handoff intent packet (for IPC to Ark) ─────────────────────────────

@dataclass
class HandoffPacket:
    """Small payload to communicate handoff intent to Ark (if IPC available)."""
    intent: str = HandoffIntent.NONE
    target_type: str = "none"
    target_x: float = 0.0
    target_y: float = 0.0
    target_z: float = 0.0
    confidence: float = 0.0
    expiry_time: float = 0.0     # game time after which this is stale

    def is_valid(self, now: float) -> bool:
        return self.intent != HandoffIntent.NONE and now < self.expiry_time

    def to_dict(self) -> dict:
        return {
            "intent": self.intent,
            "target_type": self.target_type,
            "target": [self.target_x, self.target_y, self.target_z],
            "confidence": round(self.confidence, 3),
            "expiry": round(self.expiry_time, 3),
        }

    @classmethod
    def from_plan(cls, plan: HandoffPlan, now: float, ttl: float = 0.4) -> "HandoffPacket":
        tp = plan.target_point
        return cls(
            intent=plan.intent,
            target_type=plan.target_type,
            target_x=tp.x if tp else 0.0,
            target_y=tp.y if tp else 0.0,
            target_z=tp.z if tp else 0.0,
            confidence=plan.handoff_quality,
            expiry_time=now + ttl,
        )


# Singleton for in-process IPC (same process as Ark)
_shared_handoff: Optional[HandoffPacket] = None


def publish_handoff(packet: HandoffPacket) -> None:
    global _shared_handoff
    _shared_handoff = packet


def consume_handoff(now: float) -> Optional[HandoffPacket]:
    global _shared_handoff
    if _shared_handoff is not None and _shared_handoff.is_valid(now):
        pkt = _shared_handoff
        _shared_handoff = None
        return pkt
    return None
