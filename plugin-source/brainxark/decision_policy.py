"""BrainXArk v0.15 – decision policy with 3-stage handoff FSM, intent-specific transitions, EV gating, quality floors, and kickoff classifier."""

from __future__ import annotations

from dataclasses import dataclass

try:
    from .handoff_planner import HandoffIntent, HandoffPlan
    from .opponent_awareness import OpponentContext
    from .role_model import RoleState
    from .teammate_intent import TeammateIntent
except Exception:
    from handoff_planner import HandoffIntent, HandoffPlan
    from opponent_awareness import OpponentContext
    from role_model import RoleState
    from teammate_intent import TeammateIntent


# ── FSM states ─────────────────────────────────────────────────────────

class FSMState:
    IDLE = "IDLE"                  # not considering Ark
    TRACK = "TRACK"                # gathering score / touch data
    STAGE_SETUP = "STAGE_SETUP"    # Brain keeps control, waiting for shot/pass lane
    COMMIT_SWITCH = "COMMIT_SWITCH" # fire switch with lead compensation
    ARK_ACTIVE = "ARK_ACTIVE"      # Ark is running


# ── v0.15: Kickoff outcomes ──────────────────────────────────────────

class KickoffOutcome:
    WON_CLEAN = "won_clean"          # ball goes to their half, we have control
    NEUTRAL_DEAD = "neutral_dead"    # ball barely moved, center-field
    LOST_TO_CORNER = "lost_corner"   # ball went to our corner
    LOST_TO_NET = "lost_net"         # ball heading toward our net
    CHEAT_POSSESSION = "cheat_poss"  # we cheated and got possession
    SCRAMBLE = "scramble"            # chaotic, unclear


# ── Tick context ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class TickContext:
    now: float
    current_mode: str
    switch_pending: bool
    in_attack_half: bool
    is_match_ended: bool
    is_round_active: bool
    is_kickoff_pause: bool
    seconds_since_kickoff_end: float
    air_touches: int
    car_has_wheel_contact: bool
    car_z: float
    ball_z: float
    distance_to_ball: float
    boost: float
    airborne_time: float
    ball_vz: float
    ark_mode_elapsed: float
    teammate: TeammateIntent
    touch_confidence: float = 0.0
    opponent: OpponentContext = OpponentContext()
    role: RoleState = RoleState()
    ball_vy: float = 0.0
    ball_speed_toward_own: float = 0.0
    ball_dist_to_own_goal: float = 9999.0
    game_team: int = -1
    last_abort_time: float = 0.0
    last_abort_reason: str = ""

    # ── v0.14 ────────────────────────────────────────────────────────
    handoff_plan: HandoffPlan = HandoffPlan()
    switch_lead_sec: float = 0.23     # from latency tracker

    # ── v0.15 ────────────────────────────────────────────────────────
    touch_ownership: str = "none"              # "self" | "teammate" | "opponent" | "contested" | "none"
    touch_ownership_confidence: float = 0.0
    possession_state: str = "NEUTRAL"          # from PossessionTracker

    # ── v0.15 SSLSENv15 ports ─────────────────────────────────────
    # Field predictor data (from field_predictor.py)
    arrival_advantage: float = 0.0             # positive = we arrive before best opp
    challenge_score: float = 0.5               # 0–1 commit confidence
    can_beat_best_opp: bool = True
    urgent_save_needed: bool = False
    best_opp_arrival: float = 999.0
    best_opp_prob: float = 0.0
    my_contact_prob: float = 0.0
    # Trajectory danger score (from geometry.py)
    trajectory_danger: float = 0.0             # 0–1 goal-mouth danger
    # Score-differential clutch (from SSLSENv15 ClutchSystem)
    score_diff: int = 0                        # our_goals - their_goals
    is_overtime: bool = False


# ── Decision ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Decision:
    decision: str
    reason: str
    ark_score: float = 0.0

    # ── v0.14 ────────────────────────────────────────────────────────
    handoff_intent: str = HandoffIntent.NONE
    handoff_quality: float = 0.0
    switch_in_sec: float = 0.0
    target_type: str = "none"
    fsm_state: str = FSMState.IDLE

    # ── v0.15 ────────────────────────────────────────────────────────
    ev_score: float = 0.0


# ── Policy ─────────────────────────────────────────────────────────────

class DecisionPolicy:
    STAY_BRAIN = "STAY_BRAIN"
    SWITCH_ARK = "SWITCH_ARK"
    ABORT_TO_BRAIN = "ABORT_TO_BRAIN"
    NOOP_SUPPRESSED = "NOOP_SUPPRESSED"

    def __init__(self, config) -> None:
        self.cfg = config
        self._consecutive_ark_ticks: int = 0
        self._last_ark_score: float = 0.0

        # FSM state
        self._fsm_state: str = FSMState.IDLE
        self._fsm_track_ticks: int = 0
        self._fsm_stage_enter_time: float = 0.0

        # v0.15: Kickoff classifier
        self._last_kickoff_outcome: str = "none"

    def evaluate(self, ctx: TickContext) -> Decision:
        # ── Universal suppression ──────────────────────────────────────
        if ctx.is_match_ended:
            return Decision(self.NOOP_SUPPRESSED, "match_ended")
        if not ctx.is_round_active:
            return Decision(self.NOOP_SUPPRESSED, "round_inactive")

        # ── v0.15: Kickoff classifier (replaces simple kickoff_guard) ──
        if ctx.is_kickoff_pause:
            self._reset_fsm()
            return Decision(self.NOOP_SUPPRESSED, "kickoff_pause")

        kickoff_age = ctx.seconds_since_kickoff_end
        kickoff_guard = getattr(self.cfg, "kickoff_guard_sec", 0.5)
        if kickoff_age < kickoff_guard:
            self._reset_fsm()
            return Decision(self.NOOP_SUPPRESSED, "kickoff_guard")

        kickoff_classify_enabled = getattr(self.cfg, "kickoff_classify_enabled", True)
        kickoff_classify_window = getattr(self.cfg, "kickoff_classify_window_sec", 1.5)
        if kickoff_classify_enabled and kickoff_guard <= kickoff_age < kickoff_classify_window:
            outcome = self._classify_kickoff_outcome(ctx)
            self._last_kickoff_outcome = outcome

            if outcome == KickoffOutcome.LOST_TO_NET:
                return Decision(self.STAY_BRAIN, f"kickoff:{outcome}", fsm_state=FSMState.IDLE)
            elif outcome == KickoffOutcome.SCRAMBLE:
                return Decision(self.NOOP_SUPPRESSED, f"kickoff:{outcome}")
            # WON_CLEAN, CHEAT_POSSESSION → allow normal FSM to proceed
            # NEUTRAL_DEAD, LOST_TO_CORNER → allow but FSM handles caution

        if ctx.switch_pending:
            return Decision(self.NOOP_SUPPRESSED, "switch_pending", fsm_state=self._fsm_state)

        # ── Ark-mode: abort evaluation (with post-switch lock) ─────────
        if ctx.current_mode == "Arkangel":
            self._fsm_state = FSMState.ARK_ACTIVE
            return self._evaluate_ark_abort(ctx)

        # ── Brain-mode: FSM-driven entry ───────────────────────────────
        if self.cfg.fsm_enabled:
            return self._evaluate_fsm(ctx)
        else:
            return self._evaluate_brain_entry_legacy(ctx)

    # ===================================================================
    # v0.15: KICKOFF TRANSITION CLASSIFIER
    # ===================================================================

    def _classify_kickoff_outcome(self, ctx: TickContext) -> str:
        """Classify what happened after kickoff."""
        age = ctx.seconds_since_kickoff_end

        if age < 0.3:
            return KickoffOutcome.SCRAMBLE  # too early

        # Ball heading toward our goal fast
        if ctx.ball_speed_toward_own > 1000 and ctx.ball_dist_to_own_goal < 4500:
            return KickoffOutcome.LOST_TO_NET

        # Ball in our corner area
        if ctx.ball_dist_to_own_goal < 3000 and not ctx.in_attack_half:
            return KickoffOutcome.LOST_TO_CORNER

        # Ball in their half, we're close
        if ctx.in_attack_half and ctx.distance_to_ball < 1500:
            return KickoffOutcome.WON_CLEAN

        # We have touch and it's going forward
        if ctx.touch_confidence > 0.5 and ctx.in_attack_half:
            return KickoffOutcome.CHEAT_POSSESSION

        # Ball barely moved
        if ctx.distance_to_ball > 2000 and not ctx.in_attack_half:
            return KickoffOutcome.NEUTRAL_DEAD

        return KickoffOutcome.SCRAMBLE

    # ===================================================================
    # ARK ABORT (with post-switch shot lock + v0.15 intent-specific rules)
    # ===================================================================

    def _evaluate_ark_abort(self, ctx: TickContext) -> Decision:
        cfg = self.cfg

        # Hard timeout
        if ctx.ark_mode_elapsed >= cfg.ark_max_hold_sec:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "ark_timeout", fsm_state=FSMState.ARK_ACTIVE)

        # Grace period
        if ctx.ark_mode_elapsed < cfg.ark_abort_grace_sec:
            return Decision(self.NOOP_SUPPRESSED, "ark_grace_period", fsm_state=FSMState.ARK_ACTIVE)

        # ── Post-switch shot lock ──────────────────────────────────────
        in_shot_lock = ctx.ark_mode_elapsed < cfg.post_switch_shot_lock_sec
        emergency_only = cfg.post_switch_emergency_only and in_shot_lock

        # Emergency conditions (always checked)
        if ctx.ball_speed_toward_own > cfg.counter_ball_speed_toward_own:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "counter_ball_toward_own", fsm_state=FSMState.ARK_ACTIVE)

        if cfg.counter_last_man_abort and ctx.role.is_last_man:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "became_last_man", fsm_state=FSMState.ARK_ACTIVE)

        if ctx.ball_speed_toward_own > 800.0 and ctx.ball_dist_to_own_goal < 4000.0:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "ball_line_toward_net", fsm_state=FSMState.ARK_ACTIVE)

        # v0.15: Trajectory-based danger abort (from SSLSENv15 FieldAwareness)
        danger_abort_threshold = getattr(cfg, "trajectory_danger_abort", 0.65)
        if ctx.trajectory_danger > danger_abort_threshold:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN,
                f"trajectory_danger={ctx.trajectory_danger:.2f}", fsm_state=FSMState.ARK_ACTIVE)

        # v0.15: Field predictor urgent save (from SSLSENv15 BallContactPredictor)
        if ctx.urgent_save_needed:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "urgent_save_needed", fsm_state=FSMState.ARK_ACTIVE)

        # If shot-locked, suppress non-emergency aborts
        if emergency_only:
            return Decision(self.NOOP_SUPPRESSED, f"shot_lock ({ctx.ark_mode_elapsed:.2f}s)", fsm_state=FSMState.ARK_ACTIVE)

        # ── v0.15: Intent-specific abort rules ───────────────────────
        current_intent = ctx.handoff_plan.intent
        intent_specific_enabled = getattr(cfg, "fsm_intent_specific_enabled", True)

        if intent_specific_enabled and current_intent == HandoffIntent.SHOT:
            # More commitment tolerance if contact is imminent
            if ctx.distance_to_ball < 300 and ctx.airborne_time > 0.3:
                return Decision(self.NOOP_SUPPRESSED, "shot_commit_imminent", fsm_state=FSMState.ARK_ACTIVE)

        if intent_specific_enabled and current_intent == HandoffIntent.PASS:
            # Abort faster if teammate turns away
            if hasattr(ctx.teammate, 'commit_stability') and ctx.teammate.commit_stability < 0.2:
                self._reset_fsm()
                return Decision(self.ABORT_TO_BRAIN, "pass_tm_turned_away", fsm_state=FSMState.ARK_ACTIVE)

        if intent_specific_enabled and current_intent == "EMERGENCY_CLEAR":
            # Wider abort tolerance for emergency clears
            if ctx.ark_mode_elapsed < 1.5:
                return Decision(self.NOOP_SUPPRESSED, "emergency_clear_hold", fsm_state=FSMState.ARK_ACTIVE)

        # Normal abort conditions
        landed = ctx.car_has_wheel_contact and ctx.car_z < 180.0
        ball_dropped = ctx.ball_z < 160.0
        low_boost = ctx.boost < cfg.min_boost_abort

        if landed:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "landed", fsm_state=FSMState.ARK_ACTIVE)
        if ball_dropped:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "ball_dropped", fsm_state=FSMState.ARK_ACTIVE)
        if low_boost:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "low_boost", fsm_state=FSMState.ARK_ACTIVE)

        if ctx.ball_dist_to_own_goal < cfg.counter_net_threat_distance and ctx.ball_speed_toward_own > 400.0:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "counter_net_threat", fsm_state=FSMState.ARK_ACTIVE)

        if ctx.teammate.tm_recovering and not ctx.teammate.tm_goal_side:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "teammate_lost", fsm_state=FSMState.ARK_ACTIVE)

        if ctx.opponent.nearest_opp_eta < 0.3 and ctx.opponent.threat_level > 0.6:
            self._reset_fsm()
            return Decision(self.ABORT_TO_BRAIN, "opponent_possession", fsm_state=FSMState.ARK_ACTIVE)

        return Decision(self.STAY_BRAIN, "ark_holding", fsm_state=FSMState.ARK_ACTIVE)

    # ===================================================================
    # 3-STAGE FSM: IDLE → TRACK → STAGE_SETUP → COMMIT_SWITCH
    # With v0.15: intent-specific timing, quality floors, EV gating
    # ===================================================================

    def _evaluate_fsm(self, ctx: TickContext) -> Decision:
        cfg = self.cfg
        plan = ctx.handoff_plan

        # ── Hard gates (always block) ──────────────────────────────────
        if cfg.role_last_man_guard and ctx.role.is_last_man:
            self._reset_fsm()
            return Decision(self.STAY_BRAIN, "last_man_guard", fsm_state=FSMState.IDLE)

        if ctx.last_abort_time > 0.0:
            since_abort = ctx.now - ctx.last_abort_time
            if since_abort < cfg.ark_reentry_cooldown_sec:
                self._reset_fsm()
                return Decision(self.STAY_BRAIN, f"reentry_cooldown ({since_abort:.1f}s)", fsm_state=FSMState.IDLE)

        if ctx.teammate.distance_to_me < cfg.teammate_proximity_guard:
            self._reset_fsm()
            return Decision(self.STAY_BRAIN, "teammate_proximity", fsm_state=FSMState.IDLE)

        # ── Compute ark score (v0.13 legacy) ───────────────────────────
        score, reasons = self._compute_ark_score(ctx)
        self._last_ark_score = score

        threshold = cfg.ark_score_threshold
        if ctx.last_abort_time > 0.0 and (ctx.now - ctx.last_abort_time) < cfg.ark_reentry_cooldown_sec * 2.0:
            threshold = cfg.ark_reentry_boost_threshold

        # v0.15: Score-differential clutch scaling (from SSLSENv15 ClutchSystem)
        clutch_enabled = getattr(cfg, "clutch_scaling_enabled", True)
        if clutch_enabled:
            threshold = self._clutch_adjust(ctx, threshold)

        # ── v0.15: Emergency clear fast-path ─────────────────────────
        if plan.intent == "EMERGENCY_CLEAR":
            self._reset_fsm()
            return Decision(
                self.SWITCH_ARK,
                f"emergency_clear:{plan.reason}",
                ark_score=score,
                handoff_intent=plan.intent,
                handoff_quality=plan.handoff_quality,
                switch_in_sec=0.0,
                target_type=plan.target_type,
                fsm_state=FSMState.COMMIT_SWITCH,
            )

        # ── State machine transitions ──────────────────────────────────

        if self._fsm_state == FSMState.IDLE:
            if score >= threshold:
                self._fsm_state = FSMState.TRACK
                self._fsm_track_ticks = 1
                return Decision(self.STAY_BRAIN, f"fsm:IDLE→TRACK ({score:.2f})", ark_score=score, fsm_state=FSMState.TRACK)
            return Decision(self.STAY_BRAIN, f"ark_score_low ({score:.2f})", ark_score=score, fsm_state=FSMState.IDLE)

        if self._fsm_state == FSMState.TRACK:
            if score < threshold:
                self._reset_fsm()
                return Decision(self.STAY_BRAIN, f"fsm:TRACK→IDLE (score dropped {score:.2f})", ark_score=score, fsm_state=FSMState.IDLE)

            self._fsm_track_ticks += 1

            # v0.15: intent-specific track ticks
            intent_specific = getattr(cfg, "fsm_intent_specific_enabled", True)
            if intent_specific:
                track_ticks_needed = {
                    HandoffIntent.SHOT: getattr(cfg, "fsm_track_ticks_shot", 2),
                    HandoffIntent.PASS: getattr(cfg, "fsm_track_ticks_pass", 3),
                    "EMERGENCY_CLEAR": getattr(cfg, "fsm_track_ticks_emergency", 1),
                }.get(plan.intent, cfg.fsm_track_to_stage_ticks)
            else:
                track_ticks_needed = cfg.fsm_track_to_stage_ticks

            if self._fsm_track_ticks >= track_ticks_needed:
                self._fsm_state = FSMState.STAGE_SETUP
                self._fsm_stage_enter_time = ctx.now
                return Decision(self.STAY_BRAIN, f"fsm:TRACK→STAGE ({self._fsm_track_ticks} ticks)",
                                ark_score=score, fsm_state=FSMState.STAGE_SETUP)
            return Decision(self.STAY_BRAIN, f"fsm:TRACK ({self._fsm_track_ticks}/{track_ticks_needed})",
                            ark_score=score, fsm_state=FSMState.TRACK)

        if self._fsm_state == FSMState.STAGE_SETUP:
            if score < threshold * 0.8:  # slight relaxation – don't bounce between stages
                self._reset_fsm()
                return Decision(self.STAY_BRAIN, f"fsm:STAGE→IDLE (score dropped {score:.2f})", ark_score=score, fsm_state=FSMState.IDLE)

            stage_elapsed = ctx.now - self._fsm_stage_enter_time

            # v0.15: Intent-specific stage timeout
            intent = plan.intent
            intent_specific = getattr(cfg, "fsm_intent_specific_enabled", True)
            if intent_specific:
                stage_timeout = {
                    HandoffIntent.SHOT: getattr(cfg, "fsm_stage_timeout_shot_sec", 0.35),
                    HandoffIntent.PASS: getattr(cfg, "fsm_stage_timeout_pass_sec", 0.60),
                    HandoffIntent.CONTROL: getattr(cfg, "fsm_stage_timeout_control_sec", 0.40),
                    "EMERGENCY_CLEAR": getattr(cfg, "fsm_stage_timeout_emergency_sec", 0.10),
                }.get(intent, cfg.fsm_stage_max_sec)

                quality_threshold = {
                    HandoffIntent.SHOT: getattr(cfg, "fsm_quality_threshold_shot", 0.35),
                    HandoffIntent.PASS: getattr(cfg, "fsm_quality_threshold_pass", 0.30),
                    "EMERGENCY_CLEAR": getattr(cfg, "fsm_quality_threshold_emergency", 0.10),
                }.get(intent, cfg.handoff_quality_threshold)
            else:
                stage_timeout = cfg.fsm_stage_max_sec
                quality_threshold = cfg.handoff_quality_threshold

            # v0.15: Dynamic stage timeout from opponent formation
            rec_attack = getattr(ctx.opponent, "recommended_attack", "default")
            if rec_attack == "immediate_shot" and intent_specific:
                stage_timeout *= 0.5  # halve timeout for immediate shots

            # Check handoff plan quality
            handoff_ok = (
                plan.handoff_quality >= quality_threshold
                and plan.intent in (HandoffIntent.SHOT, HandoffIntent.PASS, "EMERGENCY_CLEAR")
            )
            timing_ok = plan.recommended_switch_in <= (cfg.switch_fire_window_ms / 1000.0)

            if handoff_ok and timing_ok:
                # v0.15: Quality floor gate
                quality_floors_enabled = getattr(cfg, "quality_floors_enabled", True)
                if quality_floors_enabled:
                    floors_ok, floor_reason = self._check_quality_floors(ctx, plan)
                    if not floors_ok:
                        return Decision(self.STAY_BRAIN,
                            f"fsm:STAGE floor_fail ({floor_reason})",
                            ark_score=score, fsm_state=FSMState.STAGE_SETUP)

                # v0.15: EV + Purpose gate
                ev_gating_enabled = getattr(cfg, "ev_gating_enabled", True)
                if ev_gating_enabled:
                    ev, ev_reason = self._compute_ev_score(ctx, plan)
                    purpose_ok, purpose_reason = self._purpose_gate(ctx, plan, ev)
                    if not purpose_ok:
                        return Decision(self.STAY_BRAIN,
                            f"fsm:STAGE purpose_fail ({purpose_reason}) {ev_reason}",
                            ark_score=score, ev_score=ev, fsm_state=FSMState.STAGE_SETUP)
                else:
                    ev = 0.0

                # Ready to commit!
                self._fsm_state = FSMState.COMMIT_SWITCH
                self._reset_fsm()
                return Decision(
                    self.SWITCH_ARK,
                    f"fsm:STAGE→COMMIT ({plan.intent}:{plan.target_type} q={plan.handoff_quality:.2f})",
                    ark_score=score,
                    handoff_intent=plan.intent,
                    handoff_quality=plan.handoff_quality,
                    switch_in_sec=plan.recommended_switch_in,
                    target_type=plan.target_type,
                    fsm_state=FSMState.COMMIT_SWITCH,
                    ev_score=ev,
                )

            if handoff_ok and not timing_ok:
                # Good plan but not time to fire yet – hold in STAGE
                return Decision(self.STAY_BRAIN,
                    f"fsm:STAGE hold ({plan.intent}:{plan.target_type} switch_in={plan.recommended_switch_in:.3f}s)",
                    ark_score=score, handoff_intent=plan.intent, handoff_quality=plan.handoff_quality,
                    switch_in_sec=plan.recommended_switch_in, target_type=plan.target_type,
                    fsm_state=FSMState.STAGE_SETUP)

            # Stage timeout: fall back to v0.13-style (if score + hysteresis pass)
            if stage_elapsed >= stage_timeout:
                if not cfg.handoff_required and score >= threshold:
                    self._reset_fsm()
                    return Decision(
                        self.SWITCH_ARK,
                        f"fsm:STAGE timeout fallback ({score:.2f}): {' + '.join(reasons)}",
                        ark_score=score, fsm_state=FSMState.COMMIT_SWITCH)
                else:
                    self._reset_fsm()
                    return Decision(self.STAY_BRAIN,
                        f"fsm:STAGE timeout no handoff (q={plan.handoff_quality:.2f})",
                        ark_score=score, fsm_state=FSMState.IDLE)

            return Decision(self.STAY_BRAIN,
                f"fsm:STAGE waiting (q={plan.handoff_quality:.2f} intent={plan.intent})",
                ark_score=score, handoff_intent=plan.intent, handoff_quality=plan.handoff_quality,
                fsm_state=FSMState.STAGE_SETUP)

        # Shouldn't reach here
        self._reset_fsm()
        return Decision(self.STAY_BRAIN, "fsm:unknown_state", fsm_state=FSMState.IDLE)

    def _reset_fsm(self) -> None:
        self._fsm_state = FSMState.IDLE
        self._fsm_track_ticks = 0
        self._fsm_stage_enter_time = 0.0
        self._consecutive_ark_ticks = 0

    # ===================================================================
    # v0.15: QUALITY FLOORS (per-component minimums)
    # ===================================================================

    def _check_quality_floors(self, ctx: TickContext, plan: HandoffPlan) -> tuple:
        """Check per-component minimums. Returns (passed: bool, reason: str)."""
        cfg = self.cfg

        if plan.intent in (HandoffIntent.SHOT, "EMERGENCY_CLEAR"):
            # Touch ownership must be confident
            floor_touch = getattr(cfg, "floor_touch_confidence", 0.50)
            if ctx.touch_confidence < floor_touch:
                return False, f"floor:touch_conf={ctx.touch_confidence:.2f}<{floor_touch}"

            # Lane must not be fully blocked
            floor_lane = getattr(cfg, "floor_max_lane_block", 0.75)
            if plan.best_target and plan.best_target.lane_block > floor_lane:
                return False, f"floor:lane_block={plan.best_target.lane_block:.2f}>{floor_lane}"

            # Alignment must be reasonable
            floor_align = getattr(cfg, "floor_min_alignment", 0.25)
            if plan.best_target and plan.best_target.alignment < floor_align:
                return False, f"floor:alignment={plan.best_target.alignment:.2f}<{floor_align}"

            # Counter-risk must not be extreme
            floor_counter = getattr(cfg, "floor_max_counter_risk", 0.70)
            if ctx.role.counter_risk > floor_counter:
                return False, f"floor:counter_risk={ctx.role.counter_risk:.2f}>{floor_counter}"

            # ETA must be within horizon
            pred_horizon = getattr(cfg, "ball_prediction_horizon", 0.6)
            if plan.time_to_next_touch >= pred_horizon * 0.95:
                return False, "floor:eta_at_horizon"

        elif plan.intent == HandoffIntent.PASS:
            # Teammate must be receive-ready (from Upgrade 7)
            if hasattr(ctx.teammate, 'receive_window_open') and not ctx.teammate.receive_window_open:
                return False, "floor:tm_receive_closed"

            floor_pass_lane = getattr(cfg, "floor_max_pass_lane_block", 0.60)
            if plan.best_target and plan.best_target.lane_block > floor_pass_lane:
                return False, f"floor:pass_lane_block={plan.best_target.lane_block:.2f}"

        return True, "all_floors_passed"

    # ===================================================================
    # v0.15: EV GATING + ZERO-WASTE POLICY
    # ===================================================================

    def _compute_ev_score(self, ctx: TickContext, plan: HandoffPlan) -> tuple:
        """Expected value: threat_gain - counter_risk - uncertainty - setup_alternative.

        Returns (ev: float, reason: str).
        """
        cfg = self.cfg

        # Threat gain: how much pressure does this switch create?
        threat_gain = plan.handoff_quality * 0.4
        if plan.intent == HandoffIntent.SHOT:
            threat_gain += plan.shot_score * 0.3
        elif plan.intent == HandoffIntent.PASS:
            threat_gain += plan.pass_score * 0.25
            if hasattr(ctx.teammate, 'commit_stability'):
                threat_gain += ctx.teammate.commit_stability * 0.15

        # Counter-risk penalty
        counter_weight = getattr(cfg, "counter_risk_weight", 1.0)
        counter_penalty = ctx.role.counter_risk * counter_weight * 0.3

        # Execution uncertainty
        uncertainty = 0.0
        pred_horizon = getattr(cfg, "ball_prediction_horizon", 0.6)
        if plan.time_to_next_touch > pred_horizon * 0.8:
            uncertainty += 0.15  # ETA at horizon edge = unreliable
        if ctx.touch_confidence < 0.5:
            uncertainty += 0.10
        if ctx.possession_state == "CONTESTED":
            uncertainty += 0.15

        # Setup alternative: could one more Brain touch improve things?
        setup_value = 0.0
        if plan.intent == HandoffIntent.SHOT and plan.best_target:
            if plan.best_target.alignment < 0.5:
                setup_value += 0.10  # setup touch could improve alignment
        if ctx.air_touches < 2 and ctx.touch_confidence < 0.7:
            setup_value += 0.08  # another touch might establish control

        ev = threat_gain - counter_penalty - uncertainty - setup_value
        reason = (f"ev={ev:.2f}(gain={threat_gain:.2f}"
                  f"-risk={counter_penalty:.2f}"
                  f"-unc={uncertainty:.2f}"
                  f"-setup={setup_value:.2f})")
        return max(0.0, ev), reason

    def _purpose_gate(self, ctx: TickContext, plan: HandoffPlan, ev: float) -> tuple:
        """Final gate: does this switch have purpose?

        Returns (passed: bool, reason: str).
        """
        cfg = self.cfg
        zero_waste = getattr(cfg, "zero_waste_enabled", True)

        if not zero_waste:
            return True, "zero_waste_disabled"

        # No meaningful pressure gain
        ev_min = getattr(cfg, "ev_min_threshold", 0.10)
        if ev < ev_min:
            return False, f"low_ev={ev:.2f}"

        # Same outcome with setup touch
        if plan.handoff_quality < 0.35 and ctx.air_touches < 2:
            return False, "setup_touch_better"

        # Teammate not synced (for passes)
        if plan.intent == HandoffIntent.PASS:
            if hasattr(ctx.teammate, 'commit_stability') and ctx.teammate.commit_stability < 0.3:
                return False, "tm_not_synced"

        # Recovery leaves free counter
        if ctx.role.counter_risk > 0.5 and not ctx.role.teammate_covering:
            return False, "recovery_risk"

        # Likely 50/50 neutral/bad (from possession state) —
        # UNLESS the 50/50 commit score says we should go for it (v0.15 SSLSENv15 port)
        if ctx.possession_state in ("CONTESTED", "SCRAMBLE"):
            fifty_threshold = getattr(cfg, "fifty_commit_threshold", 0.58)
            fifty_score = self._fifty_fifty_score(ctx)
            if fifty_score >= fifty_threshold:
                pass  # override: 50/50 score high enough to commit anyway
            else:
                return False, f"bad_possession={ctx.possession_state}(50={fifty_score:.2f})"

        return True, "purpose_ok"

    # ===================================================================
    # LEGACY v0.13-style entry (when FSM disabled)
    # ===================================================================

    def _evaluate_brain_entry_legacy(self, ctx: TickContext) -> Decision:
        cfg = self.cfg
        plan = ctx.handoff_plan

        if cfg.role_last_man_guard and ctx.role.is_last_man:
            self._consecutive_ark_ticks = 0
            return Decision(self.STAY_BRAIN, "last_man_guard")

        if ctx.last_abort_time > 0.0:
            since_abort = ctx.now - ctx.last_abort_time
            if since_abort < cfg.ark_reentry_cooldown_sec:
                self._consecutive_ark_ticks = 0
                return Decision(self.STAY_BRAIN, f"reentry_cooldown ({since_abort:.1f}s)")

        if ctx.teammate.distance_to_me < cfg.teammate_proximity_guard:
            self._consecutive_ark_ticks = 0
            return Decision(self.STAY_BRAIN, "teammate_proximity")

        score, reasons = self._compute_ark_score(ctx)
        self._last_ark_score = score

        threshold = cfg.ark_score_threshold
        if ctx.last_abort_time > 0.0 and (ctx.now - ctx.last_abort_time) < cfg.ark_reentry_cooldown_sec * 2.0:
            threshold = cfg.ark_reentry_boost_threshold

        # Handoff quality gate (v0.14 addition even in legacy mode)
        if cfg.handoff_required:
            handoff_ok = (
                plan.handoff_quality >= cfg.handoff_quality_threshold
                and plan.intent in (HandoffIntent.SHOT, HandoffIntent.PASS)
                and plan.recommended_switch_in <= (cfg.switch_fire_window_ms / 1000.0)
            )
            if not handoff_ok:
                self._consecutive_ark_ticks = 0
                return Decision(self.STAY_BRAIN,
                    f"handoff_not_ready (q={plan.handoff_quality:.2f} intent={plan.intent})",
                    ark_score=score, handoff_intent=plan.intent, handoff_quality=plan.handoff_quality)

        if score >= threshold:
            self._consecutive_ark_ticks += 1
        else:
            self._consecutive_ark_ticks = 0
            return Decision(self.STAY_BRAIN, f"ark_score_low ({score:.2f})", ark_score=score)

        if self._consecutive_ark_ticks < cfg.ark_score_consecutive_ticks:
            return Decision(self.STAY_BRAIN,
                f"ark_hysteresis ({self._consecutive_ark_ticks}/{cfg.ark_score_consecutive_ticks})",
                ark_score=score)

        self._consecutive_ark_ticks = 0
        return Decision(
            self.SWITCH_ARK,
            f"finish_window ({score:.2f}): {' + '.join(reasons)}",
            ark_score=score,
            handoff_intent=plan.intent,
            handoff_quality=plan.handoff_quality,
            switch_in_sec=plan.recommended_switch_in,
            target_type=plan.target_type,
        )

    # ===================================================================
    # SCORED COMPONENTS (carried from v0.13)
    # ===================================================================

    def _compute_ark_score(self, ctx: TickContext) -> tuple[float, list[str]]:
        cfg = self.cfg
        score = 0.0
        reasons: list[str] = []

        if ctx.touch_confidence >= cfg.touch_confidence_threshold:
            score += 0.25
            reasons.append(f"touch_conf={ctx.touch_confidence:.2f}")
        elif ctx.air_touches >= 1:
            score += 0.12
            reasons.append(f"raw_touches={ctx.air_touches}")
        else:
            return score, reasons

        car_airborne = (not ctx.car_has_wheel_contact) and ctx.car_z > cfg.min_car_air_height
        if car_airborne:
            score += 0.10
            reasons.append("car_airborne")
        else:
            return score, reasons

        if ctx.ball_z > cfg.min_ball_air_height:
            score += 0.10
            reasons.append("ball_air")
        else:
            return score, reasons

        if ctx.distance_to_ball < cfg.max_control_distance:
            score += 0.10
            reasons.append(f"dist={ctx.distance_to_ball:.0f}")
        if ctx.boost >= cfg.min_boost_finish:
            score += 0.08
            reasons.append(f"boost={ctx.boost:.0f}")
        if ctx.airborne_time >= cfg.min_air_time_before_handoff:
            score += 0.05
            reasons.append(f"air_t={ctx.airborne_time:.2f}")
        if ctx.ball_vz > -80.0:
            score += 0.05
            reasons.append("ball_rising")

        if ctx.in_attack_half:
            score += 0.07
            reasons.append("attack_half")
        else:
            score -= 0.05

        if ctx.teammate.intent != "challenge" or ctx.teammate.confidence < cfg.teammate_challenge_confidence:
            score += 0.05
            reasons.append("tm_clear")
        else:
            score -= 0.10
            reasons.append("tm_challenge_risk")

        if ctx.teammate.closer_and_approaching:
            score -= 0.10
            reasons.append("tm_closer")

        if cfg.role_require_cover and ctx.role.teammate_covering:
            score += 0.08
            reasons.append("tm_covering")
        elif cfg.role_require_cover and not ctx.role.teammate_covering:
            score -= 0.08
            reasons.append("no_tm_cover")

        if ctx.opponent.nearest_opp_eta < cfg.opp_challenge_eta_threshold:
            score -= 0.12
            reasons.append(f"opp_eta={ctx.opponent.nearest_opp_eta:.1f}")
        if ctx.opponent.opp_prejumping:
            score -= 0.10
            reasons.append("opp_prejump")
        if ctx.opponent.both_behind_play:
            score += 0.08
            reasons.append("opps_behind")
        if ctx.opponent.threat_level > 0.6:
            score -= 0.10
            reasons.append(f"opp_threat={ctx.opponent.threat_level:.2f}")

        if ctx.role.counter_risk > 0.5:
            score -= 0.12 * cfg.counter_risk_weight
            reasons.append(f"counter_risk={ctx.role.counter_risk:.2f}")

        if ctx.teammate.reliability_score < 0.3:
            score -= 0.05
            reasons.append("tm_unreliable")
        elif ctx.teammate.reliability_score > 0.7:
            score += 0.03
            reasons.append("tm_reliable")

        # ── v0.14: handoff quality bonus ─────────────────────────────
        hq = ctx.handoff_plan.handoff_quality
        if hq > 0.5:
            score += 0.06
            reasons.append(f"handoff_q={hq:.2f}")
        elif hq < 0.2:
            score -= 0.04
            reasons.append("handoff_low")

        # ── v0.15: Possession state bonus/penalty ────────────────────
        if ctx.possession_state == "SECURE":
            score += 0.05
            reasons.append("secure_possession")
        elif ctx.possession_state in ("CONTESTED", "SCRAMBLE"):
            score -= 0.08
            reasons.append(f"possession={ctx.possession_state}")
        elif ctx.possession_state == "OPPONENT":
            score -= 0.10
            reasons.append("opp_possession")

        score = max(0.0, min(1.0, score))
        return score, reasons

    # ===================================================================
    # v0.15: 50/50 COMMIT SCORING (from SSLSENv15 _FiftyFiftyEngine)
    # ===================================================================

    @staticmethod
    def _fifty_fifty_score(ctx: TickContext) -> float:
        """8-factor weighted 50/50 commit score (0–1).

        Adapted from SSLSENv15's _FiftyFiftyEngine.evaluate().
        Only the scoring model is ported — execution (flip/aim) is controller
        output that BrainXArk cannot use.

        Weights: arrival 30%, heading 20%, speed 15%, boost 10%,
                 ball_dir 10%, opp_heading 10%, sit_score 5%.
        """
        factors: dict[str, float] = {}

        # 1. Arrival advantage (from field predictor)
        arr_adv = ctx.arrival_advantage
        if arr_adv > 0.20:
            factors["arrival"] = 1.0
        elif arr_adv > 0.0:
            factors["arrival"] = 0.75
        elif arr_adv > -0.15:
            factors["arrival"] = 0.50
        elif arr_adv > -0.35:
            factors["arrival"] = 0.30
        else:
            factors["arrival"] = 0.05

        # 2. Heading alignment (simplified — use touch confidence as proxy)
        if ctx.touch_confidence > 0.8:
            factors["heading"] = 1.0
        elif ctx.touch_confidence > 0.6:
            factors["heading"] = 0.80
        elif ctx.touch_confidence > 0.3:
            factors["heading"] = 0.50
        else:
            factors["heading"] = 0.15

        # 3. Speed advantage (inferred from distance + airborne time)
        if ctx.distance_to_ball < 400 and ctx.airborne_time > 0.3:
            factors["speed"] = 0.85
        elif ctx.distance_to_ball < 800:
            factors["speed"] = 0.60
        else:
            factors["speed"] = 0.30

        # 4. Boost advantage
        if ctx.boost > 60:
            factors["boost"] = 1.0
        elif ctx.boost > 30:
            factors["boost"] = 0.70
        elif ctx.boost > 15:
            factors["boost"] = 0.45
        else:
            factors["boost"] = 0.20

        # 5. Ball trajectory direction (toward us = good)
        if ctx.ball_speed_toward_own > 500:
            factors["ball_dir"] = 0.15  # ball moving toward our goal = bad
        elif ctx.in_attack_half:
            factors["ball_dir"] = 0.80  # in their half = good
        else:
            factors["ball_dir"] = 0.40

        # 6. Opponent heading alignment
        if ctx.opponent.nearest_opp_challenge_angle < 0.3:
            factors["opp_head"] = 0.80  # opp facing away from ball
        elif ctx.opponent.nearest_opp_challenge_angle < 0.6:
            factors["opp_head"] = 0.50
        else:
            factors["opp_head"] = 0.20  # opp well-aligned to challenge

        # 7. Situational score from field predictor
        factors["sit_score"] = ctx.challenge_score

        # Weighted commit score
        weights = {
            "arrival": 0.30, "heading": 0.20, "speed": 0.15,
            "boost": 0.10, "ball_dir": 0.10, "opp_head": 0.10,
            "sit_score": 0.05,
        }
        return sum(weights.get(k, 0.0) * v for k, v in factors.items())

    # ===================================================================
    # v0.15: CLUTCH SCALING (from SSLSENv15 _ClutchSystemV2)
    # ===================================================================

    def _clutch_adjust(self, ctx: TickContext, threshold: float) -> float:
        """Adjust FSM threshold based on game score and overtime.

        * Winning by 2+ → raise threshold (play conservative)
        * Losing by 2+ → lower threshold (accept riskier switches)
        * Overtime → tighten slightly (precision matters)
        * Close game → no change

        Returns the adjusted threshold.
        """
        diff = ctx.score_diff

        if ctx.is_overtime:
            # OT: tighten quality — avoid unnecessary risk
            return threshold * 1.05

        if diff >= 3:
            return threshold * 1.15  # very conservative
        elif diff >= 2:
            return threshold * 1.08  # slightly conservative
        elif diff <= -3:
            return threshold * 0.82  # desperation mode
        elif diff <= -2:
            return threshold * 0.88  # aggressive
        elif diff <= -1:
            return threshold * 0.94  # slightly aggressive

        return threshold  # close game — unchanged
