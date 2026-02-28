"""BrainXArk v0.15 – 2v2 meta-controller with handoff planning, latency compensation, and shot/pass intent."""

from __future__ import annotations

import math
import time
from typing import Any, Optional

try:
    from .comms import TeamComms
    from .config import BrainXArkConfig
    from .decision_policy import DecisionPolicy, TickContext
    from .diagnostics import Diagnostics
    from .field_predictor import FieldPredictor
    from .geometry import Vec3, forward_from_rotation, trajectory_danger_score
    from .handoff_planner import (
        HandoffIntent,
        HandoffPacket,
        HandoffPlan,
        HandoffPlanner,
        publish_handoff,
    )
    from .opponent_awareness import infer_opponent_context
    from .possession import PossessionTracker
    from .role_model import infer_role
    from .switch_latency import SwitchLatencyTracker
    from .switch_transport import SwitchTransport
    from .teammate_intent import infer_teammate_intent
except Exception:
    from comms import TeamComms
    from config import BrainXArkConfig
    from decision_policy import DecisionPolicy, TickContext
    from diagnostics import Diagnostics
    from field_predictor import FieldPredictor
    from geometry import Vec3, forward_from_rotation, trajectory_danger_score
    from handoff_planner import (
        HandoffIntent,
        HandoffPacket,
        HandoffPlan,
        HandoffPlanner,
        publish_handoff,
    )
    from opponent_awareness import infer_opponent_context
    from possession import PossessionTracker
    from role_model import infer_role
    from switch_latency import SwitchLatencyTracker
    from switch_transport import SwitchTransport
    from teammate_intent import infer_teammate_intent


def _distance3(a: Any, b: Any) -> float:
    dx = float(a.x) - float(b.x)
    dy = float(a.y) - float(b.y)
    dz = float(a.z) - float(b.z)
    return math.sqrt(dx * dx + dy * dy + dz * dz)


class BrainXArkCore:
    def __init__(self, player_index: int = 0, ConsoleLogger: Any = None, BotController: Any = None) -> None:
        self.config = BrainXArkConfig.from_env()
        self.diag = Diagnostics(
            logger=ConsoleLogger,
            debug_enabled=self.config.debug_enabled,
            cooldown_sec=self.config.debug_cooldown_sec,
            repeat_limit=self.config.debug_repeat_limit,
        )
        self.transport = SwitchTransport(
            bot_controller=BotController, diagnostics=self.diag, config=self.config,
        )
        self.policy = DecisionPolicy(self.config)
        self.planner = HandoffPlanner(self.config)
        self.latency = SwitchLatencyTracker(
            alpha=self.config.switch_latency_ewma_alpha,
            default_confirm_ms=self.config.switch_lead_base_ms,
            default_settle_ms=self.config.switch_lead_settle_ms,
            safety_margin_ms=self.config.switch_lead_safety_ms,
        )

        self.player_index = player_index
        self.playername = "default"
        self.game_tick_packet = None
        self.game_team: Optional[int] = None

        # Switch state
        self.current_mode = "Brainbot"
        self._last_switch_time = 0.0
        self._switch_pending = False
        self._switch_target: Optional[str] = None
        self._switch_request_time = 0.0
        self._switch_confirmed_via: Optional[str] = None
        self._switch_retry_count = 0
        self._ark_enter_time = 0.0
        self._last_abort_time = 0.0
        self._last_abort_reason = ""
        self._ark_first_touch_seen = False  # for settle latency

        # Air-touch tracking
        self._air_touches = 0
        self._touch_confidence = 0.0
        self._last_touch_time = 0.0
        self._last_ball_velocity = None
        self._airborne_start_time: Optional[float] = None

        # v0.15: Touch ownership attribution
        self._touch_ownership: str = "none"           # "self" | "teammate" | "opponent" | "contested" | "none"
        self._touch_ownership_time: float = 0.0       # when ownership was last established
        self._touch_ownership_confidence: float = 0.0  # ownership confidence (decays over time)
        self._contested_touch_count: int = 0           # touches from multiple players in window
        self._touch_recency_window: list = []          # [(time, player_index, team), ...]
        self._last_verified_touch_time: float = 0.0    # last time we definitely touched the ball

        # Game state
        self._was_kickoff_pause = False
        self._last_kickoff_end_time = 0.0
        self._match_end_logged = False
        self._last_tick_time = 0.0

        # v0.15: Possession state machine
        self.possession = PossessionTracker(config=self.config)

        # v0.15: Field predictor (per-car arrival + contact prob)
        self.field_predictor = FieldPredictor()

        # v0.15: Teammate comms / callout system
        self.comms = TeamComms(diagnostics=self.diag)

        # Last handoff plan (for diagnostics)
        self._last_handoff_plan: Optional[HandoffPlan] = None

        self.diag.info(
            f"BrainXArk v0.15 initialized (brain={self.config.brain_bot_name}, "
            f"ark={self.config.ark_bot_name}, fsm={self.config.fsm_enabled}, "
            f"handoff_ipc={self.config.handoff_ipc_enabled})",
            force=True,
        )

    # ── Identity ───────────────────────────────────────────────────────

    def Name(self) -> str:
        return "BrainXArk"

    def Description(self) -> str:
        return "2v2 meta-controller: handoff planning with shot/pass intent and latency compensation"

    def Author(self) -> str:
        return "Bxserkk + Codex"

    def Version(self) -> str:
        return "v0.15"

    # ── Time source ────────────────────────────────────────────────────

    def _get_time(self, packet: Any) -> float:
        if self.config.prefer_game_time:
            game_info = getattr(packet, "game_info", None)
            if game_info is not None:
                gt = getattr(game_info, "seconds_elapsed", None)
                if gt is not None and float(gt) > 0.0:
                    return float(gt)
        return time.time()

    # ── Packet entry point ─────────────────────────────────────────────

    def game_tick_packet_set(self, packet: Any, local_player_index: int = 0, playername: str = "default", process_id: Any = None):
        _ = process_id
        self.game_tick_packet = packet
        self.player_index = local_player_index
        self.playername = playername

        cars = getattr(packet, "game_cars", [])
        if 0 <= self.player_index < len(cars):
            self.game_team = getattr(cars[self.player_index], "team", None)

        now = self._get_time(packet)
        if self.config.tick_min_interval_sec > 0.0:
            if (now - self._last_tick_time) < self.config.tick_min_interval_sec:
                return None
        self._last_tick_time = now

        self.on_tick(now)
        return None

    # ── Main tick ──────────────────────────────────────────────────────

    def on_tick(self, now: float) -> None:
        packet = self.game_tick_packet
        if packet is None:
            return

        self._maybe_finalize_switch(now)

        cars = getattr(packet, "game_cars", [])
        if self.player_index < 0 or self.player_index >= len(cars):
            return

        my_car = cars[self.player_index]
        ball_phys = packet.game_ball.physics
        ball_loc = ball_phys.location

        game_info = getattr(packet, "game_info", None)
        is_match_ended = bool(getattr(game_info, "is_match_ended", False))
        is_round_active = bool(getattr(game_info, "is_round_active", True))
        is_kickoff_pause = bool(getattr(game_info, "is_kickoff_pause", False))

        if is_match_ended:
            if not self._match_end_logged:
                self.diag.info("match ended", force=True)
                self.diag.info(self.latency.summary(), force=True)
                if self.config.debug_dump_match_end:
                    self.diag.dump_match_summary()
                self._match_end_logged = True
            return

        if is_kickoff_pause and not self._was_kickoff_pause:
            self._reset_on_transition(now, "kickoff_start")
        if self._was_kickoff_pause and not is_kickoff_pause:
            self._last_kickoff_end_time = now
        self._was_kickoff_pause = is_kickoff_pause

        # Airborne tracking
        if not my_car.has_wheel_contact:
            if self._airborne_start_time is None:
                self._airborne_start_time = now
        else:
            self._airborne_start_time = None

        if my_car.has_wheel_contact or ball_loc.z < 160.0:
            self._reset_air_touches()

        self._detect_air_touch(my_car, ball_phys, now, packet)

        # ── Ark settle detection (for latency tracker) ─────────────────
        if self.current_mode == "Arkangel" and not self._ark_first_touch_seen:
            if self._air_touches > 0 or (self._ark_enter_time > 0 and (now - self._ark_enter_time) > 0.15):
                self._ark_first_touch_seen = True
                self.latency.on_ark_settled(now)

        # ── Teammate / opponent / role ─────────────────────────────────
        teammate = infer_teammate_intent(
            packet=packet, player_index=self.player_index,
            approach_dot_threshold=self.config.teammate_approach_dot_threshold,
            near_ball_distance=self.config.teammate_near_ball_distance,
            possession_distance=self.config.teammate_possession_distance,
            control_distance=self.config.teammate_control_distance,
            control_speed=self.config.teammate_control_speed,
            game_team=self.game_team, now=now,
        )

        opponent = infer_opponent_context(
            packet=packet, player_index=self.player_index,
            game_team=self.game_team,
            shadow_distance=self.config.opp_shadow_distance,
            prejump_height=self.config.opp_prejump_height,
        )

        role = infer_role(
            packet=packet, player_index=self.player_index,
            game_team=self.game_team,
            cover_angle_threshold=self.config.role_cover_angle_threshold,
        )

        # ── v0.15: Update possession state machine ─────────────────────
        possession_state = self.possession.update(
            now=now,
            touch_ownership=self._touch_ownership,
            touch_confidence=self._touch_ownership_confidence,
            distance_to_ball=_distance3(my_car.physics.location, ball_loc),
            nearest_opp_eta=opponent.nearest_opp_eta,
            threat_level=opponent.threat_level,
            air_touches=self._air_touches,
            teammate_possession=teammate.has_possession,
            ball_speed_toward_own=(max(0.0, -float(ball_phys.velocity.y)) if self.game_team == 0
                                   else max(0.0, float(ball_phys.velocity.y)) if self.game_team == 1
                                   else 0.0),
        )
        self.diag.count(f"possession:{possession_state}")

        # ── v0.15: Touch ownership decay ─────────────────────────────────
        if self._touch_ownership != "none":
            decay_rate = getattr(self.config, "touch_ownership_decay_rate", 0.15)
            elapsed = now - self._touch_ownership_time
            decay = elapsed * decay_rate * 10  # per 0.1s
            self._touch_ownership_confidence = max(0.0, self._touch_ownership_confidence - decay)
            if self._touch_ownership_confidence < 0.1:
                self._touch_ownership = "none"

        # ── Extract Vec3s for planner ──────────────────────────────────
        car_pos = Vec3.from_packet(my_car.physics.location)
        car_vel = Vec3.from_packet(my_car.physics.velocity)
        ball_pos = Vec3.from_packet(ball_loc)
        ball_vel = Vec3.from_packet(ball_phys.velocity)

        try:
            car_fwd = forward_from_rotation(my_car.physics.rotation)
        except Exception:
            car_fwd = car_vel.normalized()

        # ── Handoff planner ────────────────────────────────────────────
        handoff_plan = self.planner.plan(
            car_pos=car_pos, car_vel=car_vel, car_fwd=car_fwd,
            ball_pos=ball_pos, ball_vel=ball_vel,
            boost=float(getattr(my_car, "boost", 0.0)),
            game_team=self.game_team if self.game_team is not None else -1,
            switch_lead_sec=self.latency.switch_lead_sec,
            teammate=teammate, opponent=opponent, role=role,
            touch_confidence=self._touch_confidence,
            air_touches=self._air_touches,
            airborne_time=(now - self._airborne_start_time) if self._airborne_start_time else 0.0,
            opp_positions=opponent.opp_positions,
            tm_pos=teammate.tm_pos, tm_vel=teammate.tm_vel,
        )
        self._last_handoff_plan = handoff_plan

        # ── Computed fields ────────────────────────────────────────────
        if self.game_team == 0:
            in_attack_half = bool(ball_loc.y > 0.0)
            ball_speed_toward_own = max(0.0, -float(ball_phys.velocity.y))
            own_goal_y = -5120.0
        elif self.game_team == 1:
            in_attack_half = bool(ball_loc.y < 0.0)
            ball_speed_toward_own = max(0.0, float(ball_phys.velocity.y))
            own_goal_y = 5120.0
        else:
            in_attack_half = False
            ball_speed_toward_own = 0.0
            own_goal_y = 0.0

        # ── v0.15: Field predictor (per-car kinematic arrival) ────────
        fp = self.field_predictor.predict(
            packet=packet, player_index=self.player_index,
            ball_pos=ball_pos, ball_vel=ball_vel,
            own_goal_y=own_goal_y, now=now,
        )

        # ── v0.15: Trajectory danger score ────────────────────────────
        traj_danger = trajectory_danger_score(
            ball_pos, ball_vel, own_goal_y, horizon=0.8, steps=10,
        )

        # ── v0.15: Score differential + overtime ──────────────────────
        score_diff = 0
        is_overtime = False
        try:
            if game_info is not None:
                is_overtime = bool(getattr(game_info, "is_overtime", False))
            teams_info = getattr(packet, "teams", None)
            if teams_info is not None and len(teams_info) >= 2:
                if self.game_team == 0:
                    score_diff = int(teams_info[0].score) - int(teams_info[1].score)
                elif self.game_team == 1:
                    score_diff = int(teams_info[1].score) - int(teams_info[0].score)
        except Exception:
            pass

        airborne_time = (now - self._airborne_start_time) if self._airborne_start_time else 0.0
        ark_mode_elapsed = (now - self._ark_enter_time) if self._ark_enter_time > 0.0 else 0.0

        ctx = TickContext(
            now=now,
            current_mode=self.current_mode,
            switch_pending=self._switch_pending,
            in_attack_half=in_attack_half,
            is_match_ended=is_match_ended,
            is_round_active=is_round_active,
            is_kickoff_pause=is_kickoff_pause,
            seconds_since_kickoff_end=(now - self._last_kickoff_end_time) if self._last_kickoff_end_time > 0.0 else 999.0,
            air_touches=self._air_touches,
            car_has_wheel_contact=bool(my_car.has_wheel_contact),
            car_z=float(my_car.physics.location.z),
            ball_z=float(ball_loc.z),
            distance_to_ball=_distance3(my_car.physics.location, ball_loc),
            boost=float(getattr(my_car, "boost", 0.0)),
            airborne_time=airborne_time,
            ball_vz=float(ball_phys.velocity.z),
            ark_mode_elapsed=ark_mode_elapsed,
            teammate=teammate,
            touch_confidence=self._touch_confidence,
            opponent=opponent,
            role=role,
            ball_vy=float(ball_phys.velocity.y),
            ball_speed_toward_own=ball_speed_toward_own,
            ball_dist_to_own_goal=abs(float(ball_loc.y) - own_goal_y),
            game_team=self.game_team if self.game_team is not None else -1,
            last_abort_time=self._last_abort_time,
            last_abort_reason=self._last_abort_reason,
            handoff_plan=handoff_plan,
            switch_lead_sec=self.latency.switch_lead_sec,
            # v0.15
            touch_ownership=self._touch_ownership,
            touch_ownership_confidence=self._touch_ownership_confidence,
            possession_state=self.possession.state,
            # v0.15: SSLSENv15 ports
            arrival_advantage=fp.arrival_advantage,
            challenge_score=fp.challenge_score,
            can_beat_best_opp=fp.can_beat_best_opp,
            urgent_save_needed=fp.urgent_save_needed,
            best_opp_arrival=fp.best_opp_arrival,
            best_opp_prob=fp.best_opp_prob,
            my_contact_prob=fp.my_contact_prob,
            trajectory_danger=traj_danger,
            score_diff=score_diff,
            is_overtime=is_overtime,
        )

        # ── Evaluate decision ──────────────────────────────────────────
        decision = self.policy.evaluate(ctx)

        if decision.decision == DecisionPolicy.SWITCH_ARK and self.current_mode != "Arkangel":
            self._request_switch("Arkangel", now, decision.reason)
            self.diag.count("switch_attempts_ark")
            self.diag.count(f"handoff_intent:{decision.handoff_intent}")

            # Publish handoff IPC
            if self.config.handoff_ipc_enabled and handoff_plan.intent in (HandoffIntent.SHOT, HandoffIntent.PASS):
                pkt = HandoffPacket.from_plan(handoff_plan, now, ttl=self.config.handoff_ipc_ttl_sec)
                publish_handoff(pkt)
                self.diag.debug(f"published handoff: {pkt.intent}:{pkt.target_type} conf={pkt.confidence:.2f}")

        elif decision.decision == DecisionPolicy.ABORT_TO_BRAIN and self.current_mode == "Arkangel":
            self._request_switch("Brainbot", now, decision.reason)
            self._last_abort_time = now
            self._last_abort_reason = decision.reason
            self.diag.count("abort_to_brain")
            self.diag.count(f"abort:{decision.reason}")
            self.diag.abort(f"Ark abort: {decision.reason}")

        elif decision.decision == DecisionPolicy.NOOP_SUPPRESSED:
            self.diag.debug(f"suppressed: {decision.reason}")

        # ── v0.15: Teammate comms callouts ────────────────────────────
        if self.config.comms_enabled:
            self.comms.update(now, ctx)

    # ── State reset ────────────────────────────────────────────────────

    def _reset_on_transition(self, now: float, reason: str) -> None:
        if self.current_mode == "Arkangel":
            self._request_switch("Brainbot", now, f"transition_reset:{reason}")
        self._reset_air_touches()
        self._switch_pending = False
        self._switch_target = None
        self._switch_confirmed_via = None
        self._switch_retry_count = 0
        self._ark_first_touch_seen = False
        self.policy._reset_fsm()
        self.diag.debug(f"state reset: {reason}")

    # ── Switch request ─────────────────────────────────────────────────

    def _request_switch(self, mode: str, now: float, reason: str) -> None:
        if now - self._last_switch_time < self.config.switch_debounce_sec:
            return

        target_bot = self.config.ark_bot_name if mode == "Arkangel" else self.config.brain_bot_name
        role = "ark" if mode == "Arkangel" else "brain"

        result = self.transport.enable(botname=target_bot, source="plugin_brainxark", role=role)
        if not result.ok:
            self.diag.warn(f"switch failed -> {mode}: {result.message}")
            self.diag.count("switch_failures")
            return

        self._switch_pending = True
        self._switch_target = mode
        self._switch_request_time = now
        self._switch_confirmed_via = "botcontroller" if result.confirmed else None
        self._switch_retry_count = 0
        self._last_switch_time = now
        self._ark_first_touch_seen = False

        # Latency tracking
        self.latency.on_switch_requested(now)

        self.diag.switch(f"requested -> {mode} via {result.method} ({reason})")

    # ── Switch finalization ────────────────────────────────────────────

    def _maybe_finalize_switch(self, now: float) -> None:
        if not self._switch_pending:
            return

        elapsed = now - self._switch_request_time
        confirm_mode = self.config.switch_confirm_mode

        if elapsed >= self.config.switch_timeout_sec:
            target = self._switch_target
            self._switch_pending = False
            self._switch_target = None
            self._switch_confirmed_via = None
            self._switch_retry_count = 0
            self.current_mode = "Brainbot"
            self._ark_enter_time = 0.0
            self._reset_air_touches()
            self.transport.enable(botname=self.config.brain_bot_name, source="plugin_brainxark_timeout", role="brain")
            self.diag.warn(f"switch timeout waiting for {target}; forced Brainbot")
            self.diag.count("switch_timeouts")
            return

        if confirm_mode in ("verified", "strict"):
            retry_interval = self.config.switch_retry_interval_sec
            if (self._switch_confirmed_via is None
                    and self._switch_retry_count < self.config.switch_retry_count
                    and elapsed > retry_interval * (self._switch_retry_count + 1)):
                target_bot = self.config.ark_bot_name if self._switch_target == "Arkangel" else self.config.brain_bot_name
                role = "ark" if self._switch_target == "Arkangel" else "brain"
                result = self.transport.enable(botname=target_bot, source="plugin_brainxark_retry", role=role)
                self._switch_retry_count += 1
                if result.confirmed:
                    self._switch_confirmed_via = "botcontroller"
                self.diag.count("switch_retries")

        confirmed = False
        if confirm_mode == "time_only":
            confirmed = elapsed >= self.config.switch_confirm_sec
        elif confirm_mode == "verified":
            if self._switch_confirmed_via == "botcontroller":
                confirmed = True
            elif elapsed >= self.config.switch_confirm_sec:
                confirmed = True
                self._switch_confirmed_via = "time_fallback"
        elif confirm_mode == "strict":
            confirmed = self._switch_confirmed_via == "botcontroller"

        if not confirmed:
            return

        target_mode = self._switch_target or "Brainbot"
        previous = self.current_mode
        self.current_mode = target_mode
        self._switch_pending = False
        self._switch_target = None

        if target_mode == "Arkangel":
            self._ark_enter_time = now
            self._ark_first_touch_seen = False
        else:
            self._ark_enter_time = 0.0
            self._reset_air_touches()

        via = self._switch_confirmed_via or "unknown"
        self._switch_confirmed_via = None
        self._switch_retry_count = 0

        # Latency tracking
        self.latency.on_switch_confirmed(now, method=via)

        self.diag.switch(f"confirmed -> {self.current_mode} (was {previous}) via {via}")
        self.diag.count(f"switch_confirmed:{target_mode}")

    # ── Air-touch detection ────────────────────────────────────────────

    def _detect_air_touch(self, my_car: Any, ball_phys: Any, now: float, packet: Any) -> bool:
        if my_car.has_wheel_contact:
            return False

        my_loc = my_car.physics.location
        ball_loc = ball_phys.location
        ball_vel = ball_phys.velocity
        current_vel = (float(ball_vel.x), float(ball_vel.y), float(ball_vel.z))

        if self._last_ball_velocity is None:
            self._last_ball_velocity = current_vel
            return False

        dv = math.sqrt(sum((a - b) ** 2 for a, b in zip(current_vel, self._last_ball_velocity)))
        dist = _distance3(my_loc, ball_loc)
        raw_touch = dv > self.config.touch_delta_threshold and dist < self.config.touch_distance_threshold

        if raw_touch and (now - self._last_touch_time) > self.config.min_touch_interval:
            self._air_touches += 1
            self._last_touch_time = now

            confidence = self.config.touch_confidence_base
            ownership_verified = False
            touch_player_index = -1
            touch_team = -1

            try:
                latest_touch = getattr(packet.game_ball, "latest_touch", None)
                if latest_touch is not None:
                    touch_player_index = getattr(latest_touch, "player_index", -1)
                    touch_team = getattr(latest_touch, "team", -1)
                    if touch_player_index == self.player_index:
                        confidence += self.config.touch_ownership_bonus
                        ownership_verified = True
                    elif touch_team == self.game_team:
                        confidence -= 0.20
                    else:
                        confidence -= 0.30
            except Exception:
                pass

            # v0.15: Touch direction match — ball velocity change aligns with car→ball?
            my_vel = my_car.physics.velocity
            rel_speed = math.hypot(current_vel[0] - float(my_vel.x), current_vel[1] - float(my_vel.y))
            if rel_speed > 100.0 and dist < 300.0:
                confidence += 0.08

            # v0.15: Additional direction match bonus
            if self._last_ball_velocity is not None and dist < 300.0:
                dv_x = current_vel[0] - self._last_ball_velocity[0]
                dv_y = current_vel[1] - self._last_ball_velocity[1]
                car_to_ball_x = float(ball_loc.x) - float(my_loc.x)
                car_to_ball_y = float(ball_loc.y) - float(my_loc.y)
                ctb_len = math.hypot(car_to_ball_x, car_to_ball_y)
                dv_len = math.hypot(dv_x, dv_y)
                if ctb_len > 1.0 and dv_len > 1.0:
                    direction_dot = (dv_x * car_to_ball_x + dv_y * car_to_ball_y) / (dv_len * ctb_len)
                    if direction_dot > 0.5:
                        confidence += 0.10

            confidence = max(0.0, min(1.0, confidence))
            self._touch_confidence = max(self._touch_confidence, confidence)

            # ── v0.15: Touch recency window + ownership classification ──
            recency_window_sec = getattr(self.config, "touch_recency_window_sec", 0.5)
            self._touch_recency_window.append((now, touch_player_index, touch_team))
            self._touch_recency_window = [
                e for e in self._touch_recency_window if (now - e[0]) < recency_window_sec
            ]

            if ownership_verified:
                self._touch_ownership = "self"
                self._touch_ownership_time = now
                self._touch_ownership_confidence = confidence
                self._last_verified_touch_time = now
            elif touch_team == self.game_team:
                self._touch_ownership = "teammate"
                self._touch_ownership_time = now
                self._touch_ownership_confidence = confidence
            else:
                # Check for contested: multiple different players in window
                unique_players = set(e[1] for e in self._touch_recency_window if e[1] >= 0)
                contested_threshold = getattr(self.config, "touch_contested_threshold", 2)
                if len(unique_players) >= contested_threshold:
                    self._touch_ownership = "contested"
                    self._contested_touch_count += 1
                    self._touch_ownership_confidence = min(confidence, 0.5)
                else:
                    self._touch_ownership = "opponent"
                    self._touch_ownership_confidence = confidence
                self._touch_ownership_time = now

            self.diag.debug(
                f"air touch #{self._air_touches} dv={dv:.1f} conf={confidence:.2f} "
                f"({'VERIFIED' if ownership_verified else 'inferred'}) "
                f"ownership={self._touch_ownership}"
            )

        self._last_ball_velocity = current_vel
        return raw_touch

    def _reset_air_touches(self) -> None:
        if self._air_touches > 0:
            self.diag.debug(f"reset air touches (had {self._air_touches}, conf={self._touch_confidence:.2f})")
        self._air_touches = 0
        self._touch_confidence = 0.0
        self._last_ball_velocity = None
        # v0.15: Reset ownership on touch reset
        self._touch_ownership = "none"
        self._touch_ownership_confidence = 0.0
        self._touch_recency_window.clear()


# ===================================================================
# Plugin wrapper
# ===================================================================

class plugin_BrainXArk:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        player_index = kwargs.get("player_index", 0)
        if not isinstance(player_index, int):
            player_index = 0

        console_logger = kwargs.get("ConsoleLogger", kwargs.get("console_logger", None))
        bot_controller = kwargs.get("BotController", kwargs.get("bot_controller", None))

        if len(args) >= 1:
            first = args[0]
            if callable(first):
                console_logger = first
            elif isinstance(first, int):
                player_index = first
        if len(args) >= 2:
            second = args[1]
            if callable(args[0]) and (callable(second) or second is None):
                bot_controller = second
            else:
                console_logger = second
        if len(args) >= 3:
            bot_controller = args[2]

        self._core = BrainXArkCore(
            player_index=player_index, ConsoleLogger=console_logger, BotController=bot_controller,
        )

    def Name(self) -> str:
        return self._core.Name()

    def Description(self) -> str:
        return self._core.Description()

    def Author(self) -> str:
        return self._core.Author()

    def Version(self) -> str:
        return self._core.Version()

    def game_tick_packet_set(self, packet: Any, local_player_index: int = 0, playername: str = "default", process_id: Any = None):
        return self._core.game_tick_packet_set(packet, local_player_index=local_player_index, playername=playername, process_id=process_id)

    def main(self):
        return None

    def __getattr__(self, name: str):
        return getattr(self._core, name)
