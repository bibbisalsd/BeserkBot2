"""BrainXArk v0.15 – field predictor: per-car arrival times, contact probabilities, and challenge scoring.

Adapted from SSLSENv15 BallContactPredictor. Produces decision-making data
(arrival_advantage, challenge_score, can_beat_best_opp, urgent_save_needed)
without any controller output.  All outputs feed into TickContext for the
decision policy and handoff planner.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, List, Optional

try:
    from .geometry import (
        GOAL_HALF_WIDTH,
        Vec3,
        forward_from_rotation,
        predict_ball_collision,
    )
except Exception:
    from geometry import (
        GOAL_HALF_WIDTH,
        Vec3,
        forward_from_rotation,
        predict_ball_collision,
    )


# ── Physics constants (from SSLSENv15 BallContactPredictor) ──────────
THROTTLE_ACCEL = 1166.0    # uu/s² ground throttle acceleration
BOOST_ACCEL = 991.667      # uu/s² boost acceleration
MAX_SPEED_EST = 2300.0     # uu/s hard cap
K_TURN_COST = 0.35         # extra seconds per radian of heading error
AERIAL_THRESH = 260.0      # ball z above which aerial is needed
AERIAL_OVERHEAD = 0.25     # fixed seconds for jump + orient
K_PROB_DECAY = 2.8         # exponential decay rate for contact prob
COMMIT_THRESH = 0.62       # challenge_score threshold → commit


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


# ── Data classes ─────────────────────────────────────────────────────

@dataclass(frozen=True)
class CarArrival:
    """Per-car arrival time and intercept data."""
    car_index: int
    team: int
    arrival_time: float = 999.0
    intercept_pos: Optional[Vec3] = None
    contact_prob: float = 0.0
    heading_score: float = 0.0
    height_score: float = 0.0
    boost_score: float = 0.0
    is_challenging: bool = False


@dataclass(frozen=True)
class FieldPrediction:
    """Result of the field predictor for a single tick.

    These values feed directly into TickContext and are consumed by
    decision_policy.py and handoff_planner.py.
    """
    my_arrival: float = 999.0
    my_intercept: Optional[Vec3] = None
    my_contact_prob: float = 0.0
    best_opp_arrival: float = 999.0
    best_opp_prob: float = 0.0
    arrival_advantage: float = 0.0       # positive = we arrive first
    can_beat_best_opp: bool = True
    challenge_score: float = 0.5         # 0–1 commit confidence
    urgent_save_needed: bool = False
    opp_arrivals: List[CarArrival] = field(default_factory=list)
    tm_arrivals: List[CarArrival] = field(default_factory=list)


# ── Main predictor ───────────────────────────────────────────────────

class FieldPredictor:
    """Per-car kinematic arrival solver with contact probability distribution.

    Call ``predict()`` once per tick.  Internally caches at ~30 Hz to keep CPU
    cost low.  Produces ``FieldPrediction`` which is consumed by the decision
    policy (commit gate) and handoff planner (arrival advantage).
    """

    # Sampling parameters for ball trajectory search
    N_ARRIVAL_SAMPLES = 42
    MAX_PRED_T = 4.0
    CACHE_INTERVAL = 1.0 / 30.0  # re-evaluate at 30 Hz

    def __init__(self) -> None:
        self._cache_time: float = 0.0
        self._cached: Optional[FieldPrediction] = None

    def predict(
        self,
        packet: Any,
        player_index: int,
        ball_pos: Vec3,
        ball_vel: Vec3,
        own_goal_y: float,
        now: float,
    ) -> FieldPrediction:
        """Return current FieldPrediction (cached at ~30 Hz)."""
        if self._cached is not None and (now - self._cache_time) < self.CACHE_INTERVAL:
            return self._cached

        self._cache_time = now
        try:
            result = self._predict_inner(packet, player_index, ball_pos, ball_vel, own_goal_y)
        except Exception:
            result = FieldPrediction()
        self._cached = result
        return result

    def _predict_inner(
        self,
        packet: Any,
        player_index: int,
        ball_pos: Vec3,
        ball_vel: Vec3,
        own_goal_y: float,
    ) -> FieldPrediction:
        cars = getattr(packet, "game_cars", [])
        if player_index < 0 or player_index >= len(cars):
            return FieldPrediction()

        my_car = cars[player_index]
        my_team = int(getattr(my_car, "team", 0))

        # ── Stage 1: Compute arrival time for every car ──────────────
        arrivals: dict[int, tuple[float, Optional[Vec3]]] = {}
        for idx in range(len(cars)):
            car = cars[idx]
            if getattr(car, "is_demolished", False):
                arrivals[idx] = (999.0, None)
                continue
            c_pos = Vec3.from_packet(car.physics.location)
            c_vel = Vec3.from_packet(car.physics.velocity)
            c_boost = float(getattr(car, "boost", 0))
            on_ground = bool(getattr(car, "has_wheel_contact", True))
            try:
                c_fwd = forward_from_rotation(car.physics.rotation)
            except Exception:
                c_fwd = c_vel.normalized()
            t_arr, ipt = self._car_arrival_time(
                c_pos, c_vel, c_fwd, c_boost, on_ground, ball_pos, ball_vel,
            )
            arrivals[idx] = (t_arr, ipt)

        my_arrival, my_intercept = arrivals.get(player_index, (999.0, None))

        # ── Stage 2: Raw probabilities ───────────────────────────────
        valid_arrivals = [t for t, _ in arrivals.values() if t < 900.0]
        t_min = min(valid_arrivals) if valid_arrivals else 0.1
        t_min = max(t_min, 0.01)

        raw_probs: dict[int, float] = {}
        for idx, (t_arr, ipt) in arrivals.items():
            car = cars[idx]
            raw_probs[idx] = self._raw_prob(car, t_arr, t_min, ipt, ball_pos)

        # ── Stage 3: Normalise ───────────────────────────────────────
        total = sum(raw_probs.values()) or 1.0
        norm_probs = {idx: p / total for idx, p in raw_probs.items()}

        # ── Stage 4: Build per-car CarArrival objects ────────────────
        opp_list: List[CarArrival] = []
        tm_list: List[CarArrival] = []

        for idx in range(len(cars)):
            if idx == player_index:
                continue
            car = cars[idx]
            if getattr(car, "is_demolished", False):
                continue
            c_team = int(getattr(car, "team", 0))
            t_arr, ipt = arrivals.get(idx, (999.0, None))
            prob = norm_probs.get(idx, 0.0)
            c_boost = float(getattr(car, "boost", 0))
            try:
                c_fwd = forward_from_rotation(car.physics.rotation)
            except Exception:
                c_fwd = Vec3()
            h_sc = self._heading_score(c_fwd, car, ipt, ball_pos)
            ht_sc = self._height_score(car, ball_pos)
            b_sc = _clamp(c_boost / 100.0, 0.0, 1.0)

            c_vel = Vec3.from_packet(car.physics.velocity)
            spd = c_vel.length2d()
            challenging = t_arr < 0.90 and h_sc > 0.45 and spd > 380

            ca = CarArrival(
                car_index=idx, team=c_team,
                arrival_time=t_arr, intercept_pos=ipt,
                contact_prob=prob,
                heading_score=h_sc, height_score=ht_sc,
                boost_score=b_sc,
                is_challenging=challenging,
            )
            if c_team == my_team:
                tm_list.append(ca)
            else:
                opp_list.append(ca)

        # ── Stage 5: Field-level signals ─────────────────────────────
        best_opp: Optional[CarArrival] = None
        if opp_list:
            best_opp = max(opp_list, key=lambda a: a.contact_prob)

        best_opp_prob = best_opp.contact_prob if best_opp else 0.0
        best_opp_arrival = best_opp.arrival_time if best_opp else 999.0
        my_norm_prob = norm_probs.get(player_index, 0.0)
        arrival_adv = best_opp_arrival - my_arrival  # positive = we're faster
        can_beat = arrival_adv > -0.05  # 50ms margin

        chal_score = self._challenge_score(
            my_norm_prob, arrival_adv,
            best_opp is not None and best_opp.is_challenging,
            ball_pos, own_goal_y,
        )

        urgent = self._urgent_save(best_opp, ball_pos, ball_vel, own_goal_y)

        return FieldPrediction(
            my_arrival=my_arrival,
            my_intercept=my_intercept,
            my_contact_prob=my_norm_prob,
            best_opp_arrival=best_opp_arrival,
            best_opp_prob=best_opp_prob,
            arrival_advantage=arrival_adv,
            can_beat_best_opp=can_beat,
            challenge_score=chal_score,
            urgent_save_needed=urgent,
            opp_arrivals=opp_list,
            tm_arrivals=tm_list,
        )

    # ── Stage 1 helper: kinematic arrival time ───────────────────────

    def _car_arrival_time(
        self,
        car_pos: Vec3,
        car_vel: Vec3,
        car_fwd: Vec3,
        car_boost: float,
        on_ground: bool,
        ball_pos: Vec3,
        ball_vel: Vec3,
    ) -> tuple[float, Optional[Vec3]]:
        """Return (arrival_time, intercept_pos) using kinematic model.

        Samples the ball's predicted path at N non-uniform points (denser
        near t=0) and finds the earliest time the car can reach each point.
        """
        accel = THROTTLE_ACCEL + (BOOST_ACCEL if car_boost > 10 else 0.0)

        best_t: float = math.inf
        best_pt: Optional[Vec3] = None

        n = self.N_ARRIVAL_SAMPLES
        for i in range(n):
            # Non-uniform sampling: denser near t=0 via power curve
            t_ball = self.MAX_PRED_T * (i / max(n - 1, 1)) ** 1.6 + 0.04
            if t_ball > self.MAX_PRED_T:
                break
            if t_ball >= best_t:
                break  # subsequent samples can't improve

            pred = predict_ball_collision(ball_pos, ball_vel, t_ball, substeps=4)
            to_pt = pred.pos - car_pos
            d = to_pt.length()
            if d < 60:
                return 0.0, pred.pos  # on top of ball

            dir_to = to_pt.normalized()
            v_proj = _clamp(car_vel.dot(dir_to), 0.0, MAX_SPEED_EST)

            disc = v_proj ** 2 + 2.0 * accel * d
            if disc < 0:
                continue
            t_raw = (-v_proj + math.sqrt(disc)) / max(accel, 1.0)

            # Turn penalty: angle between car forward and intercept direction
            cos_a = _clamp(car_fwd.dot(dir_to), -1.0, 1.0)
            theta = math.acos(cos_a)
            turn_pen = theta * K_TURN_COST

            # Aerial overhead: high ball, car on ground
            aerial_pen = 0.0
            if pred.pos.z > AERIAL_THRESH and on_ground:
                aerial_pen = AERIAL_OVERHEAD
                if car_boost < 20:
                    aerial_pen += 0.40  # costly without boost

            t_adj = t_raw + turn_pen + aerial_pen

            if t_adj <= t_ball * 1.10 and t_ball < best_t:
                best_t = t_ball
                best_pt = pred.pos

        return best_t, best_pt

    # ── Stage 2 helper: raw probability ──────────────────────────────

    def _raw_prob(
        self,
        car: Any,
        t_arr: float,
        t_min: float,
        intercept: Optional[Vec3],
        ball_pos: Vec3,
    ) -> float:
        """Un-normalised contact probability for one car."""
        if getattr(car, "is_demolished", False):
            return 0.0
        t_delta = max(t_arr - t_min, 0.0)
        base = math.exp(-K_PROB_DECAY * t_delta)

        try:
            c_fwd = forward_from_rotation(car.physics.rotation)
        except Exception:
            c_fwd = Vec3()
        h_score = self._heading_score(c_fwd, car, intercept, ball_pos)
        ht_score = self._height_score(car, ball_pos)
        b_score = 0.5 + 0.5 * _clamp(float(getattr(car, "boost", 0)) / 100.0, 0.0, 1.0)
        return base * (0.50 * h_score + 0.25 * ht_score + 0.25 * b_score)

    # ── Scoring sub-helpers ──────────────────────────────────────────

    def _heading_score(
        self,
        car_fwd: Vec3,
        car: Any,
        intercept: Optional[Vec3],
        ball_pos: Vec3,
    ) -> float:
        """0–1: how well the car faces the intercept/ball."""
        target = intercept if intercept is not None else ball_pos
        try:
            car_pos = Vec3.from_packet(car.physics.location)
            to_tgt = (target - car_pos).normalized()
            return _clamp((car_fwd.dot(to_tgt) + 1.0) * 0.5, 0.0, 1.0)
        except Exception:
            return 0.5

    @staticmethod
    def _height_score(car: Any, ball_pos: Vec3) -> float:
        """0–1: how reachable the ball's altitude is for this car."""
        car_z = float(car.physics.location.z)
        on_ground = bool(getattr(car, "has_wheel_contact", True))
        if on_ground:
            if ball_pos.z < AERIAL_THRESH:
                return 1.0
            return _clamp(1.0 - (ball_pos.z - AERIAL_THRESH) / 800.0, 0.20, 1.0)
        else:
            return _clamp(1.0 - abs(ball_pos.z - car_z) / 600.0, 0.10, 1.0)

    # ── Challenge score ──────────────────────────────────────────────

    @staticmethod
    def _challenge_score(
        my_prob: float,
        arrival_adv: float,
        opp_committing: bool,
        ball_pos: Vec3,
        own_goal_y: float,
    ) -> float:
        """0–1 indicating how confidently we should challenge for ball."""
        score = 0.45 + 0.40 * my_prob
        score += 0.35 * _clamp(arrival_adv / 0.5, -1.0, 1.0)
        if opp_committing:
            score -= 0.12
        # Urgency bonus: ball in our own half
        ball_own = (
            (own_goal_y > 0 and ball_pos.y > 0)
            or (own_goal_y < 0 and ball_pos.y < 0)
        )
        if ball_own:
            score += 0.10
        return _clamp(score, 0.0, 1.0)

    # ── Urgent save ──────────────────────────────────────────────────

    @staticmethod
    def _urgent_save(
        best_opp: Optional[CarArrival],
        ball_pos: Vec3,
        ball_vel: Vec3,
        own_goal_y: float,
    ) -> bool:
        """True when opponent likely touches the ball AND it threatens our goal."""
        if best_opp is None or best_opp.contact_prob < 0.65:
            return False

        # Ball heading toward our goal
        goal_dir = Vec3(0.0, own_goal_y, 0.0) - ball_pos
        goal_dir_n = goal_dir.normalized()
        flat_dot = ball_vel.x * goal_dir_n.x + ball_vel.y * goal_dir_n.y
        if flat_dot > 300:
            return True

        # Opponent intercept is near our goal
        ipt = best_opp.intercept_pos
        if ipt is not None:
            if abs(ipt.y - own_goal_y) < 2200 and abs(ipt.x) < GOAL_HALF_WIDTH * 1.2:
                return True

        return False
