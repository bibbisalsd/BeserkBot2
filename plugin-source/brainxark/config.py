"""BrainXArk v0.15 – configuration with handoff planning, latency compensation, and shot/pass tuning."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Optional

# ---------------------------------------------------------------------------
# Env helpers
# ---------------------------------------------------------------------------

def _read_float_env(name: str, default: float, min_value: Optional[float] = None, max_value: Optional[float] = None) -> float:
    raw = os.getenv(name)
    value = float(default) if raw is None else float(raw) if raw else float(default)
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = float(default)
    if min_value is not None:
        value = max(min_value, value)
    if max_value is not None:
        value = min(max_value, value)
    return value


def _read_int_env(name: str, default: int, min_value: Optional[int] = None, max_value: Optional[int] = None) -> int:
    raw = os.getenv(name)
    value = int(default) if raw is None else int(default)
    if raw is not None:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = int(default)
    if min_value is not None:
        value = max(min_value, value)
    if max_value is not None:
        value = min(max_value, value)
    return value


def _read_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return bool(default)
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _read_str_env(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None:
        return str(default)
    value = str(raw).strip()
    return value if value else str(default)


# ---------------------------------------------------------------------------
# Config dataclass
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BrainXArkConfig:
    # ── Bot names ──────────────────────────────────────────────────────
    brain_bot_name: str = "BrainbotV2"
    ark_bot_name: str = "arkangel"

    # ── Boost thresholds ───────────────────────────────────────────────
    min_boost_finish: int = 35
    min_boost_abort: int = 15

    # ── Air / ball geometry ────────────────────────────────────────────
    min_ball_air_height: float = 220.0
    min_car_air_height: float = 140.0
    max_control_distance: float = 650.0
    min_air_time_before_handoff: float = 0.45

    # ── Air-touch detection ────────────────────────────────────────────
    min_touch_interval: float = 0.28
    touch_distance_threshold: float = 200.0
    touch_delta_threshold: float = 280.0
    touch_confidence_base: float = 0.55
    touch_ownership_bonus: float = 0.30
    touch_confidence_threshold: float = 0.65

    # ── Switch timing / transport ──────────────────────────────────────
    switch_debounce_sec: float = 0.15
    switch_confirm_sec: float = 0.15
    switch_timeout_sec: float = 2.5
    switch_confirm_mode: str = "verified"
    switch_retry_count: int = 2
    switch_retry_interval_sec: float = 0.3

    # ── Keyboard transport ─────────────────────────────────────────────
    key_ark: str = "e"
    key_brain: str = "f"
    key_hold_ms: int = 55
    key_gap_ms: int = 35
    key_repeats: int = 1
    key_use_scancodes: bool = False

    # ── Ark hold / abort ───────────────────────────────────────────────
    ark_max_hold_sec: float = 4.0
    ark_abort_grace_sec: float = 0.55

    # ── Teammate awareness ─────────────────────────────────────────────
    teammate_challenge_confidence: float = 0.60
    teammate_approach_dot_threshold: float = 0.25
    teammate_near_ball_distance: float = 1200.0
    teammate_possession_distance: float = 350.0
    teammate_control_distance: float = 700.0
    teammate_control_speed: float = 300.0
    teammate_proximity_guard: float = 500.0

    # ── Opponent awareness ─────────────────────────────────────────────
    opp_challenge_eta_threshold: float = 0.8
    opp_shadow_distance: float = 2500.0
    opp_prejump_height: float = 250.0

    # ── Role model ─────────────────────────────────────────────────────
    role_last_man_guard: bool = True
    role_require_cover: bool = True
    role_cover_angle_threshold: float = 0.35

    # ── Scored policy / hysteresis ─────────────────────────────────────
    ark_score_threshold: float = 0.60
    ark_score_consecutive_ticks: int = 3
    ark_reentry_cooldown_sec: float = 1.5
    ark_reentry_boost_threshold: float = 0.75

    # ── Counter-risk aborts ────────────────────────────────────────────
    counter_ball_speed_toward_own: float = 1400.0
    counter_net_threat_distance: float = 3000.0
    counter_last_man_abort: bool = True

    # ── Kickoff ────────────────────────────────────────────────────────
    kickoff_guard_sec: float = 0.5

    # ── Timing source ──────────────────────────────────────────────────
    prefer_game_time: bool = True

    # ── Tick throttle ──────────────────────────────────────────────────
    tick_hz: int = 120
    tick_min_interval_sec: float = 0.0

    # ── Diagnostics ────────────────────────────────────────────────────
    debug_enabled: bool = True
    debug_cooldown_sec: float = 0.25
    debug_repeat_limit: int = 5
    debug_dump_match_end: bool = True

    # ═══════════════════════════════════════════════════════════════════
    # NEW v0.14 – Handoff Planner
    # ═══════════════════════════════════════════════════════════════════

    # ── Handoff quality gate ───────────────────────────────────────────
    handoff_quality_threshold: float = 0.30       # min handoff_quality to fire switch
    handoff_required: bool = True                 # if False, fallback to v0.13-style score-only

    # ── Switch timing / lead compensation ──────────────────────────────
    switch_fire_window_ms: float = 60.0           # max ms before contact to still fire
    switch_lead_base_ms: float = 120.0            # default confirm latency estimate
    switch_lead_settle_ms: float = 80.0           # default settle latency estimate
    switch_lead_safety_ms: float = 30.0           # safety margin added to lead
    switch_latency_ewma_alpha: float = 0.25       # EWMA smoothing factor

    # ── Post-switch shot lock ──────────────────────────────────────────
    post_switch_shot_lock_sec: float = 0.25       # suppress non-emergency aborts after switch
    post_switch_emergency_only: bool = True        # only ball_toward_own / last_man can abort during lock

    # ── Shot / pass weights ────────────────────────────────────────────
    shot_lane_weight: float = 1.0                 # shot target composite weight
    pass_lane_weight: float = 0.8                 # pass target composite weight
    counter_risk_weight: float = 1.0              # multiplier on counter-risk penalty

    # ── Pass gating ────────────────────────────────────────────────────
    min_pass_teammate_eta_advantage: float = 0.4  # tm must arrive this much sooner than us

    # ── Setup touch ────────────────────────────────────────────────────
    setup_touch_min_interval_sec: float = 0.25    # don't re-classify setup touch too fast

    # ── Handoff FSM ────────────────────────────────────────────────────
    fsm_enabled: bool = True                      # enable 3-stage FSM (vs immediate switch)
    fsm_track_to_stage_ticks: int = 2             # ticks in TRACK before entering STAGE_SETUP
    fsm_stage_max_sec: float = 0.5                # max time in STAGE_SETUP before fallback

    # ── Handoff IPC ────────────────────────────────────────────────────
    handoff_ipc_enabled: bool = True              # publish handoff packet for Ark
    handoff_ipc_ttl_sec: float = 0.4              # packet expiry time

    # ── Ball prediction ────────────────────────────────────────────────
    ball_prediction_horizon: float = 0.6          # seconds ahead to predict
    ball_prediction_steps: int = 8                # granularity of prediction

    # ═══════════════════════════════════════════════════════════════════
    # NEW v0.15 – SSL-Grade Upgrades
    # ═══════════════════════════════════════════════════════════════════

    # ── Upgrade 1: Arena-accurate ball prediction ─────────────────────
    ball_prediction_collision_aware: bool = True   # use wall/floor/ceiling bounces
    ball_prediction_substeps: int = 4              # collision substeps per prediction step
    ball_bounce_damping: float = 0.6               # restitution coefficient for bounces

    # ── Upgrade 2: Touch ownership attribution ────────────────────────
    touch_ownership_decay_rate: float = 0.15       # confidence lost per 0.1s after touch
    touch_recency_window_sec: float = 0.5          # time window for tracking recent touches
    touch_contested_threshold: int = 2             # unique players in window to flag contested

    # ── Upgrade 3: Variance-aware latency compensation ────────────────
    switch_latency_variance_aware: bool = True     # use p90/p75 instead of raw EWMA
    switch_lead_intent_margin_ms: float = 20.0     # base intent margin added to lead time

    # ── Upgrade 4: Opponent archetype profiling ───────────────────────
    opp_profiling_enabled: bool = True             # track opponent behavioral archetypes
    opp_profiling_alpha: float = 0.05              # slow EWMA alpha for archetype scoring

    # ── Upgrade 5: Possession state machine ───────────────────────────
    possession_fsm_enabled: bool = True            # enable 6-state possession tracker
    possession_secure_confidence: float = 0.70     # touch confidence to reach SECURE state
    possession_scramble_timeout_sec: float = 0.8   # min duration in SCRAMBLE before exit

    # ── Upgrade 6: Wall/backboard specialization ──────────────────────
    wall_specialization_enabled: bool = True       # enable wall/backboard shot targets
    wall_play_distance_threshold: float = 500.0    # ball distance to wall for wall-play logic
    backboard_self_pass_enabled: bool = True       # enable backboard self-pass targets

    # ── Upgrade 9: Quality floors (component minimums) ────────────────
    quality_floors_enabled: bool = True            # enable per-component minimum checks
    floor_touch_confidence: float = 0.50           # min touch confidence for shot commit
    floor_max_lane_block: float = 0.75             # max lane block for shot commit
    floor_min_alignment: float = 0.25              # min alignment for shot commit
    floor_max_counter_risk: float = 0.70           # max counter risk for any commit
    floor_max_pass_lane_block: float = 0.60        # max lane block for pass commit

    # ── Upgrade 10: Kickoff transition classifier ─────────────────────
    kickoff_classify_enabled: bool = True          # classify post-kickoff outcomes
    kickoff_classify_window_sec: float = 1.5       # seconds after kickoff to classify

    # ── Upgrade 11: EV gating + zero-waste policy ─────────────────────
    ev_gating_enabled: bool = True                 # enable expected-value scoring
    ev_min_threshold: float = 0.10                 # minimum EV to allow switch
    zero_waste_enabled: bool = True                # enable purpose gate (no pointless switches)

    # ── Upgrade 12: FSM intent-specific transitions ───────────────────
    fsm_intent_specific_enabled: bool = True       # enable per-intent FSM timing
    fsm_track_ticks_shot: int = 2                  # ticks in TRACK for shot intent
    fsm_track_ticks_pass: int = 3                  # ticks in TRACK for pass intent
    fsm_track_ticks_emergency: int = 1             # ticks in TRACK for emergency clear
    fsm_stage_timeout_shot_sec: float = 0.35       # max STAGE_SETUP time for shots
    fsm_stage_timeout_pass_sec: float = 0.60       # max STAGE_SETUP time for passes
    fsm_stage_timeout_control_sec: float = 0.40    # max STAGE_SETUP time for control
    fsm_stage_timeout_emergency_sec: float = 0.10  # max STAGE_SETUP time for emergency
    fsm_quality_threshold_shot: float = 0.35       # quality gate for shot intent
    fsm_quality_threshold_pass: float = 0.30       # quality gate for pass intent
    fsm_quality_threshold_emergency: float = 0.10  # quality gate for emergency clear

    # ═══════════════════════════════════════════════════════════════════
    # NEW v0.15 – SSLSENv15 Ports
    # ═══════════════════════════════════════════════════════════════════

    # ── 50/50 commit scoring ────────────────────────────────────────
    fifty_commit_threshold: float = 0.58          # 50/50 score override for CONTESTED

    # ── Trajectory danger abort ─────────────────────────────────────
    trajectory_danger_abort: float = 0.65         # danger score above which Ark aborts

    # ── Score-differential clutch scaling ───────────────────────────
    clutch_scaling_enabled: bool = True            # adjust thresholds by game score

    # ── Teammate comms ──────────────────────────────────────────────
    comms_enabled: bool = True                     # enable teammate callout system

    def __post_init__(self) -> None:
        if self.tick_hz > 0:
            computed = 1.0 / self.tick_hz
        else:
            computed = 0.0
        object.__setattr__(self, "tick_min_interval_sec", computed)

    # ── Presets ────────────────────────────────────────────────────────

    @staticmethod
    def preset_safe() -> "BrainXArkConfig":
        return BrainXArkConfig(
            min_boost_finish=45,
            ark_score_threshold=0.75,
            ark_score_consecutive_ticks=5,
            ark_reentry_cooldown_sec=2.5,
            role_last_man_guard=True,
            role_require_cover=True,
            counter_last_man_abort=True,
            opp_challenge_eta_threshold=1.2,
            handoff_quality_threshold=0.40,
            post_switch_shot_lock_sec=0.30,
            # v0.15: conservative settings
            floor_touch_confidence=0.60,
            floor_max_lane_block=0.65,
            floor_min_alignment=0.35,
            floor_max_counter_risk=0.55,
            ev_min_threshold=0.15,
            fsm_quality_threshold_shot=0.45,
            fsm_quality_threshold_pass=0.40,
            fsm_track_ticks_shot=3,
            fsm_track_ticks_pass=4,
        )

    @staticmethod
    def preset_balanced() -> "BrainXArkConfig":
        return BrainXArkConfig()

    @staticmethod
    def preset_aggressive_2s() -> "BrainXArkConfig":
        return BrainXArkConfig(
            min_boost_finish=25,
            min_air_time_before_handoff=0.30,
            ark_score_threshold=0.50,
            ark_score_consecutive_ticks=2,
            ark_reentry_cooldown_sec=0.8,
            role_require_cover=False,
            opp_challenge_eta_threshold=0.5,
            handoff_quality_threshold=0.22,
            post_switch_shot_lock_sec=0.20,
            switch_fire_window_ms=80.0,
            # v0.15: aggressive settings
            floor_touch_confidence=0.40,
            floor_max_lane_block=0.85,
            floor_min_alignment=0.15,
            floor_max_counter_risk=0.80,
            ev_min_threshold=0.05,
            fsm_quality_threshold_shot=0.25,
            fsm_quality_threshold_pass=0.20,
            fsm_quality_threshold_emergency=0.05,
            fsm_track_ticks_shot=1,
            fsm_track_ticks_pass=2,
            fsm_stage_timeout_shot_sec=0.25,
            fsm_stage_timeout_pass_sec=0.45,
        )

    # ── Env loader ────────────────────────────────────────────────────

    @classmethod
    def from_env(cls) -> "BrainXArkConfig":
        preset_name = _read_str_env("BRAINXARK_PRESET", "balanced").lower()
        if preset_name == "safe":
            base = cls.preset_safe()
        elif preset_name in ("aggressive", "aggressive_2s"):
            base = cls.preset_aggressive_2s()
        else:
            base = cls.preset_balanced()

        return replace(
            base,
            brain_bot_name=_read_str_env("BRAINXARK_BRAIN_BOT_NAME", base.brain_bot_name),
            ark_bot_name=_read_str_env("BRAINXARK_ARK_BOT_NAME", base.ark_bot_name),
            min_boost_finish=_read_int_env("BRAINXARK_MIN_BOOST_FINISH", base.min_boost_finish, 1, 100),
            min_boost_abort=_read_int_env("BRAINXARK_MIN_BOOST_ABORT", base.min_boost_abort, 0, 100),
            min_ball_air_height=_read_float_env("BRAINXARK_MIN_BALL_AIR_HEIGHT", base.min_ball_air_height, 50.0, 1200.0),
            min_car_air_height=_read_float_env("BRAINXARK_MIN_CAR_AIR_HEIGHT", base.min_car_air_height, 30.0, 1000.0),
            max_control_distance=_read_float_env("BRAINXARK_MAX_CONTROL_DISTANCE", base.max_control_distance, 100.0, 3000.0),
            min_air_time_before_handoff=_read_float_env("BRAINXARK_MIN_AIR_TIME", base.min_air_time_before_handoff, 0.0, 4.0),
            min_touch_interval=_read_float_env("BRAINXARK_MIN_TOUCH_INTERVAL", base.min_touch_interval, 0.05, 2.0),
            touch_distance_threshold=_read_float_env("BRAINXARK_TOUCH_DISTANCE_THRESHOLD", base.touch_distance_threshold, 80.0, 600.0),
            touch_delta_threshold=_read_float_env("BRAINXARK_TOUCH_DELTA_THRESHOLD", base.touch_delta_threshold, 50.0, 2000.0),
            switch_debounce_sec=_read_float_env("BRAINXARK_SWITCH_DEBOUNCE_SEC", base.switch_debounce_sec, 0.0, 2.0),
            switch_confirm_sec=_read_float_env("BRAINXARK_SWITCH_CONFIRM_SEC", base.switch_confirm_sec, 0.05, 1.5),
            switch_timeout_sec=_read_float_env("BRAINXARK_SWITCH_TIMEOUT_SEC", base.switch_timeout_sec, 0.2, 10.0),
            switch_confirm_mode=_read_str_env("BRAINXARK_SWITCH_CONFIRM_MODE", base.switch_confirm_mode),
            switch_retry_count=_read_int_env("BRAINXARK_SWITCH_RETRY_COUNT", base.switch_retry_count, 0, 5),
            switch_retry_interval_sec=_read_float_env("BRAINXARK_SWITCH_RETRY_INTERVAL", base.switch_retry_interval_sec, 0.05, 2.0),
            key_ark=_read_str_env("BRAINXARK_KEY_ARK", base.key_ark),
            key_brain=_read_str_env("BRAINXARK_KEY_BRAIN", base.key_brain),
            key_hold_ms=_read_int_env("BRAINXARK_KEY_HOLD_MS", base.key_hold_ms, 0, 500),
            key_gap_ms=_read_int_env("BRAINXARK_KEY_GAP_MS", base.key_gap_ms, 0, 500),
            key_repeats=_read_int_env("BRAINXARK_KEY_REPEATS", base.key_repeats, 1, 5),
            key_use_scancodes=_read_bool_env("BRAINXARK_KEY_USE_SCANCODES", base.key_use_scancodes),
            ark_max_hold_sec=_read_float_env("BRAINXARK_ARK_MAX_HOLD_SEC", base.ark_max_hold_sec, 0.5, 12.0),
            ark_abort_grace_sec=_read_float_env("BRAINXARK_ARK_ABORT_GRACE_SEC", base.ark_abort_grace_sec, 0.0, 4.0),
            teammate_challenge_confidence=_read_float_env("BRAINXARK_TM_CHALLENGE_CONFIDENCE", base.teammate_challenge_confidence, 0.0, 1.0),
            teammate_approach_dot_threshold=_read_float_env("BRAINXARK_TM_APPROACH_DOT", base.teammate_approach_dot_threshold, -1.0, 1.0),
            teammate_near_ball_distance=_read_float_env("BRAINXARK_TM_NEAR_BALL_DISTANCE", base.teammate_near_ball_distance, 200.0, 4000.0),
            teammate_possession_distance=_read_float_env("BRAINXARK_TM_POSSESSION_DISTANCE", base.teammate_possession_distance, 80.0, 1500.0),
            teammate_control_distance=_read_float_env("BRAINXARK_TM_CONTROL_DISTANCE", base.teammate_control_distance, 100.0, 2500.0),
            teammate_control_speed=_read_float_env("BRAINXARK_TM_CONTROL_SPEED", base.teammate_control_speed, 0.0, 2300.0),
            teammate_proximity_guard=_read_float_env("BRAINXARK_TM_PROXIMITY_GUARD", base.teammate_proximity_guard, 50.0, 2000.0),
            opp_challenge_eta_threshold=_read_float_env("BRAINXARK_OPP_CHALLENGE_ETA", base.opp_challenge_eta_threshold, 0.1, 5.0),
            opp_shadow_distance=_read_float_env("BRAINXARK_OPP_SHADOW_DISTANCE", base.opp_shadow_distance, 500.0, 5000.0),
            opp_prejump_height=_read_float_env("BRAINXARK_OPP_PREJUMP_HEIGHT", base.opp_prejump_height, 100.0, 800.0),
            role_last_man_guard=_read_bool_env("BRAINXARK_ROLE_LAST_MAN_GUARD", base.role_last_man_guard),
            role_require_cover=_read_bool_env("BRAINXARK_ROLE_REQUIRE_COVER", base.role_require_cover),
            role_cover_angle_threshold=_read_float_env("BRAINXARK_ROLE_COVER_ANGLE", base.role_cover_angle_threshold, -1.0, 1.0),
            ark_score_threshold=_read_float_env("BRAINXARK_ARK_SCORE_THRESHOLD", base.ark_score_threshold, 0.0, 1.0),
            ark_score_consecutive_ticks=_read_int_env("BRAINXARK_ARK_CONSECUTIVE_TICKS", base.ark_score_consecutive_ticks, 1, 20),
            ark_reentry_cooldown_sec=_read_float_env("BRAINXARK_ARK_REENTRY_COOLDOWN", base.ark_reentry_cooldown_sec, 0.0, 10.0),
            ark_reentry_boost_threshold=_read_float_env("BRAINXARK_ARK_REENTRY_BOOST", base.ark_reentry_boost_threshold, 0.0, 1.0),
            counter_ball_speed_toward_own=_read_float_env("BRAINXARK_COUNTER_BALL_SPEED", base.counter_ball_speed_toward_own, 200.0, 4000.0),
            counter_net_threat_distance=_read_float_env("BRAINXARK_COUNTER_NET_DIST", base.counter_net_threat_distance, 500.0, 6000.0),
            counter_last_man_abort=_read_bool_env("BRAINXARK_COUNTER_LAST_MAN_ABORT", base.counter_last_man_abort),
            kickoff_guard_sec=_read_float_env("BRAINXARK_KICKOFF_GUARD_SEC", base.kickoff_guard_sec, 0.0, 3.0),
            prefer_game_time=_read_bool_env("BRAINXARK_PREFER_GAME_TIME", base.prefer_game_time),
            tick_hz=_read_int_env("BRAINXARK_TICK_HZ", base.tick_hz, 30, 240),
            debug_enabled=_read_bool_env("BRAINXARK_DEBUG_ENABLED", base.debug_enabled),
            debug_cooldown_sec=_read_float_env("BRAINXARK_DEBUG_COOLDOWN_SEC", base.debug_cooldown_sec, 0.0, 2.0),
            debug_repeat_limit=_read_int_env("BRAINXARK_DEBUG_REPEAT_LIMIT", base.debug_repeat_limit, 0, 50),
            debug_dump_match_end=_read_bool_env("BRAINXARK_DEBUG_DUMP_MATCH_END", base.debug_dump_match_end),
            # v0.14
            handoff_quality_threshold=_read_float_env("BRAINXARK_HANDOFF_QUALITY_THRESHOLD", base.handoff_quality_threshold, 0.0, 1.0),
            handoff_required=_read_bool_env("BRAINXARK_HANDOFF_REQUIRED", base.handoff_required),
            switch_fire_window_ms=_read_float_env("BRAINXARK_SWITCH_FIRE_WINDOW_MS", base.switch_fire_window_ms, 10.0, 300.0),
            switch_lead_base_ms=_read_float_env("BRAINXARK_SWITCH_LEAD_BASE_MS", base.switch_lead_base_ms, 30.0, 500.0),
            switch_lead_settle_ms=_read_float_env("BRAINXARK_SWITCH_LEAD_SETTLE_MS", base.switch_lead_settle_ms, 20.0, 300.0),
            switch_lead_safety_ms=_read_float_env("BRAINXARK_SWITCH_LEAD_SAFETY_MS", base.switch_lead_safety_ms, 0.0, 200.0),
            switch_latency_ewma_alpha=_read_float_env("BRAINXARK_LATENCY_EWMA_ALPHA", base.switch_latency_ewma_alpha, 0.01, 1.0),
            post_switch_shot_lock_sec=_read_float_env("BRAINXARK_POST_SWITCH_LOCK_SEC", base.post_switch_shot_lock_sec, 0.0, 1.0),
            post_switch_emergency_only=_read_bool_env("BRAINXARK_POST_SWITCH_EMERGENCY_ONLY", base.post_switch_emergency_only),
            shot_lane_weight=_read_float_env("BRAINXARK_SHOT_LANE_WEIGHT", base.shot_lane_weight, 0.1, 3.0),
            pass_lane_weight=_read_float_env("BRAINXARK_PASS_LANE_WEIGHT", base.pass_lane_weight, 0.1, 3.0),
            counter_risk_weight=_read_float_env("BRAINXARK_COUNTER_RISK_WEIGHT", base.counter_risk_weight, 0.0, 3.0),
            min_pass_teammate_eta_advantage=_read_float_env("BRAINXARK_MIN_PASS_TM_ETA_ADV", base.min_pass_teammate_eta_advantage, 0.0, 3.0),
            setup_touch_min_interval_sec=_read_float_env("BRAINXARK_SETUP_TOUCH_INTERVAL", base.setup_touch_min_interval_sec, 0.05, 2.0),
            fsm_enabled=_read_bool_env("BRAINXARK_FSM_ENABLED", base.fsm_enabled),
            fsm_track_to_stage_ticks=_read_int_env("BRAINXARK_FSM_TRACK_TICKS", base.fsm_track_to_stage_ticks, 1, 10),
            fsm_stage_max_sec=_read_float_env("BRAINXARK_FSM_STAGE_MAX_SEC", base.fsm_stage_max_sec, 0.1, 2.0),
            handoff_ipc_enabled=_read_bool_env("BRAINXARK_HANDOFF_IPC_ENABLED", base.handoff_ipc_enabled),
            handoff_ipc_ttl_sec=_read_float_env("BRAINXARK_HANDOFF_IPC_TTL", base.handoff_ipc_ttl_sec, 0.1, 2.0),
            ball_prediction_horizon=_read_float_env("BRAINXARK_BALL_PRED_HORIZON", base.ball_prediction_horizon, 0.1, 2.0),
            ball_prediction_steps=_read_int_env("BRAINXARK_BALL_PRED_STEPS", base.ball_prediction_steps, 2, 20),
            # v0.15 params
            ball_prediction_collision_aware=_read_bool_env("BRAINXARK_BALL_PRED_COLLISION", base.ball_prediction_collision_aware),
            ball_prediction_substeps=_read_int_env("BRAINXARK_BALL_PRED_SUBSTEPS", base.ball_prediction_substeps, 1, 16),
            ball_bounce_damping=_read_float_env("BRAINXARK_BALL_BOUNCE_DAMPING", base.ball_bounce_damping, 0.1, 1.0),
            touch_ownership_decay_rate=_read_float_env("BRAINXARK_TOUCH_DECAY_RATE", base.touch_ownership_decay_rate, 0.01, 1.0),
            touch_recency_window_sec=_read_float_env("BRAINXARK_TOUCH_RECENCY_SEC", base.touch_recency_window_sec, 0.1, 2.0),
            touch_contested_threshold=_read_int_env("BRAINXARK_TOUCH_CONTESTED_THRESHOLD", base.touch_contested_threshold, 1, 5),
            switch_latency_variance_aware=_read_bool_env("BRAINXARK_LATENCY_VARIANCE_AWARE", base.switch_latency_variance_aware),
            switch_lead_intent_margin_ms=_read_float_env("BRAINXARK_LATENCY_INTENT_MARGIN_MS", base.switch_lead_intent_margin_ms, 0.0, 100.0),
            opp_profiling_enabled=_read_bool_env("BRAINXARK_OPP_PROFILING", base.opp_profiling_enabled),
            opp_profiling_alpha=_read_float_env("BRAINXARK_OPP_PROFILING_ALPHA", base.opp_profiling_alpha, 0.001, 0.5),
            possession_fsm_enabled=_read_bool_env("BRAINXARK_POSSESSION_FSM", base.possession_fsm_enabled),
            possession_secure_confidence=_read_float_env("BRAINXARK_POSSESSION_SECURE_CONF", base.possession_secure_confidence, 0.3, 1.0),
            possession_scramble_timeout_sec=_read_float_env("BRAINXARK_POSSESSION_SCRAMBLE_TIMEOUT", base.possession_scramble_timeout_sec, 0.1, 3.0),
            wall_specialization_enabled=_read_bool_env("BRAINXARK_WALL_SPECIALIZATION", base.wall_specialization_enabled),
            wall_play_distance_threshold=_read_float_env("BRAINXARK_WALL_PLAY_DIST", base.wall_play_distance_threshold, 100.0, 1500.0),
            backboard_self_pass_enabled=_read_bool_env("BRAINXARK_BACKBOARD_SELF_PASS", base.backboard_self_pass_enabled),
            quality_floors_enabled=_read_bool_env("BRAINXARK_QUALITY_FLOORS", base.quality_floors_enabled),
            floor_touch_confidence=_read_float_env("BRAINXARK_FLOOR_TOUCH_CONF", base.floor_touch_confidence, 0.0, 1.0),
            floor_max_lane_block=_read_float_env("BRAINXARK_FLOOR_MAX_LANE_BLOCK", base.floor_max_lane_block, 0.0, 1.0),
            floor_min_alignment=_read_float_env("BRAINXARK_FLOOR_MIN_ALIGNMENT", base.floor_min_alignment, 0.0, 1.0),
            floor_max_counter_risk=_read_float_env("BRAINXARK_FLOOR_MAX_COUNTER_RISK", base.floor_max_counter_risk, 0.0, 1.0),
            floor_max_pass_lane_block=_read_float_env("BRAINXARK_FLOOR_MAX_PASS_LANE_BLOCK", base.floor_max_pass_lane_block, 0.0, 1.0),
            kickoff_classify_enabled=_read_bool_env("BRAINXARK_KICKOFF_CLASSIFY", base.kickoff_classify_enabled),
            kickoff_classify_window_sec=_read_float_env("BRAINXARK_KICKOFF_CLASSIFY_SEC", base.kickoff_classify_window_sec, 0.3, 5.0),
            ev_gating_enabled=_read_bool_env("BRAINXARK_EV_GATING", base.ev_gating_enabled),
            ev_min_threshold=_read_float_env("BRAINXARK_EV_MIN_THRESHOLD", base.ev_min_threshold, 0.0, 1.0),
            zero_waste_enabled=_read_bool_env("BRAINXARK_ZERO_WASTE", base.zero_waste_enabled),
            fsm_intent_specific_enabled=_read_bool_env("BRAINXARK_FSM_INTENT_SPECIFIC", base.fsm_intent_specific_enabled),
            fsm_track_ticks_shot=_read_int_env("BRAINXARK_FSM_TRACK_TICKS_SHOT", base.fsm_track_ticks_shot, 1, 10),
            fsm_track_ticks_pass=_read_int_env("BRAINXARK_FSM_TRACK_TICKS_PASS", base.fsm_track_ticks_pass, 1, 10),
            fsm_track_ticks_emergency=_read_int_env("BRAINXARK_FSM_TRACK_TICKS_EMERGENCY", base.fsm_track_ticks_emergency, 1, 10),
            fsm_stage_timeout_shot_sec=_read_float_env("BRAINXARK_FSM_STAGE_TIMEOUT_SHOT", base.fsm_stage_timeout_shot_sec, 0.05, 2.0),
            fsm_stage_timeout_pass_sec=_read_float_env("BRAINXARK_FSM_STAGE_TIMEOUT_PASS", base.fsm_stage_timeout_pass_sec, 0.05, 2.0),
            fsm_stage_timeout_control_sec=_read_float_env("BRAINXARK_FSM_STAGE_TIMEOUT_CONTROL", base.fsm_stage_timeout_control_sec, 0.05, 2.0),
            fsm_stage_timeout_emergency_sec=_read_float_env("BRAINXARK_FSM_STAGE_TIMEOUT_EMERGENCY", base.fsm_stage_timeout_emergency_sec, 0.01, 1.0),
            fsm_quality_threshold_shot=_read_float_env("BRAINXARK_FSM_QUALITY_SHOT", base.fsm_quality_threshold_shot, 0.0, 1.0),
            fsm_quality_threshold_pass=_read_float_env("BRAINXARK_FSM_QUALITY_PASS", base.fsm_quality_threshold_pass, 0.0, 1.0),
            fsm_quality_threshold_emergency=_read_float_env("BRAINXARK_FSM_QUALITY_EMERGENCY", base.fsm_quality_threshold_emergency, 0.0, 1.0),
            # v0.15: SSLSENv15 ports
            fifty_commit_threshold=_read_float_env("BRAINXARK_FIFTY_COMMIT_THRESHOLD", base.fifty_commit_threshold, 0.0, 1.0),
            trajectory_danger_abort=_read_float_env("BRAINXARK_TRAJ_DANGER_ABORT", base.trajectory_danger_abort, 0.0, 1.0),
            clutch_scaling_enabled=_read_bool_env("BRAINXARK_CLUTCH_SCALING", base.clutch_scaling_enabled),
            comms_enabled=_read_bool_env("BRAINXARK_COMMS_ENABLED", base.comms_enabled),
        )
