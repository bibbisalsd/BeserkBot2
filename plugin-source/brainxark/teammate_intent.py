"""BrainXArk v0.15 – teammate intent with receiving lane, slot ETA, headroom, commit stability, and receive-window sync."""

from __future__ import annotations

import collections
import math
from dataclasses import dataclass
from typing import Any, Deque, Optional

try:
    from .geometry import Vec3
except Exception:
    from geometry import Vec3


@dataclass(frozen=True)
class TeammateIntent:
    teammate_index: int = -1
    intent: str = "unknown"
    confidence: float = 0.0
    approach_dot: float = 0.0
    tm_ball_dist: float = 9999.0
    my_ball_dist: float = 9999.0
    near_ball: bool = False
    has_possession: bool = False
    closer_and_approaching: bool = False
    distance_to_me: float = 9999.0

    # v0.13 fields
    tm_boost: float = 0.0
    tm_airborne: bool = False
    tm_recovering: bool = False
    tm_goal_side: bool = False
    tm_ball_side: bool = False
    tm_facing_ball: bool = False
    tm_eta_to_ball: float = 9999.0
    tm_speed: float = 0.0
    reliability_score: float = 0.5

    # ── v0.14 ────────────────────────────────────────────────────────
    receiving_lane: str = "none"       # "left" | "center" | "right" | "none"
    slot_arrival_eta: float = 9999.0   # ETA to a good receiving slot
    tm_headroom: bool = False          # can jump / airborne prep available
    commit_stability: float = 0.5     # 0=likely turning away, 1=locked in commitment
    tm_pos: Optional[Vec3] = None      # raw position for handoff planner
    tm_vel: Optional[Vec3] = None      # raw velocity for handoff planner

    # ── v0.15: Receive-window sync ───────────────────────────────────
    receive_window_open: bool = False         # tm can receive pass now
    receive_angle_viable: float = 0.0         # 0-1 angle quality to target
    receive_height_ok: bool = False           # can reach expected pass height
    predicted_tm_pos_at_arrival: Optional[Vec3] = None  # where tm will be when ball arrives


# ---------------------------------------------------------------------------
# Behavior memory (unchanged from v0.13)
# ---------------------------------------------------------------------------

@dataclass
class _BehaviorEntry:
    timestamp: float
    event: str


class TeammateMemory:
    def __init__(self, max_events: int = 50) -> None:
        self._events: Deque[_BehaviorEntry] = collections.deque(maxlen=max_events)
        self._overcommit_count: int = 0
        self._cut_rotation_count: int = 0
        self._good_follow_count: int = 0
        self._reliable_cover_count: int = 0

    def record(self, timestamp: float, event: str) -> None:
        self._events.append(_BehaviorEntry(timestamp=timestamp, event=event))
        if event == "overcommit":
            self._overcommit_count += 1
        elif event == "cut_rotation":
            self._cut_rotation_count += 1
        elif event == "good_follow":
            self._good_follow_count += 1
        elif event == "reliable_cover":
            self._reliable_cover_count += 1

    @property
    def reliability_score(self) -> float:
        total = self._overcommit_count + self._cut_rotation_count + self._good_follow_count + self._reliable_cover_count
        if total == 0:
            return 0.5
        good = self._good_follow_count + self._reliable_cover_count
        bad = self._overcommit_count + self._cut_rotation_count
        return max(0.0, min(1.0, 0.5 + (good - bad) / (2.0 * total)))

    def reset(self) -> None:
        self._events.clear()
        self._overcommit_count = 0
        self._cut_rotation_count = 0
        self._good_follow_count = 0
        self._reliable_cover_count = 0


_teammate_memory = TeammateMemory()


def get_teammate_memory() -> TeammateMemory:
    return _teammate_memory


def reset_teammate_memory() -> None:
    _teammate_memory.reset()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _estimate_eta(dist: float, speed: float, boost: float) -> float:
    if dist < 1.0:
        return 0.0
    effective_speed = max(speed, 300.0)
    if boost > 20.0:
        effective_speed *= 1.25
    return dist / effective_speed


def _forward_dot_to_target(car: Any, target_loc: Any) -> float:
    rot = car.physics.rotation
    cp = math.cos(rot.pitch)
    cy = math.cos(rot.yaw)
    sy = math.sin(rot.yaw)
    fwd_x = cp * cy
    fwd_y = cp * sy
    loc = car.physics.location
    dx = float(target_loc.x) - float(loc.x)
    dy = float(target_loc.y) - float(loc.y)
    d = math.hypot(dx, dy)
    if d < 1.0:
        return 0.0
    return (fwd_x * dx + fwd_y * dy) / d


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

def infer_teammate_intent(
    packet: Any,
    player_index: int,
    approach_dot_threshold: float = 0.25,
    near_ball_distance: float = 1200.0,
    possession_distance: float = 350.0,
    control_distance: float = 700.0,
    control_speed: float = 300.0,
    game_team: Optional[int] = None,
    now: float = 0.0,
) -> TeammateIntent:
    cars = getattr(packet, "game_cars", None)
    if not cars or player_index < 0 or player_index >= len(cars):
        return TeammateIntent()

    my_car = cars[player_index]
    my_team = getattr(my_car, "team", None)
    if game_team is not None:
        my_team = game_team

    ball_loc = packet.game_ball.physics.location
    my_loc = my_car.physics.location

    # ── Find nearest teammate ──────────────────────────────────────────
    nearest_tm = None
    nearest_tm_dist = float("inf")
    nearest_tm_index = -1

    for i, car in enumerate(cars):
        if i == player_index or getattr(car, "team", None) != my_team:
            continue
        loc = car.physics.location
        tm_dist = math.hypot(float(ball_loc.x) - float(loc.x), float(ball_loc.y) - float(loc.y))
        if tm_dist < nearest_tm_dist:
            nearest_tm_dist = tm_dist
            nearest_tm = car
            nearest_tm_index = i

    if nearest_tm is None:
        return TeammateIntent()

    tm_loc = nearest_tm.physics.location
    tm_vel = nearest_tm.physics.velocity
    tm_boost_val = float(getattr(nearest_tm, "boost", 0.0))
    tm_on_ground = bool(getattr(nearest_tm, "has_wheel_contact", True))

    tm_loc_x = float(tm_loc.x)
    tm_loc_y = float(tm_loc.y)
    tm_loc_z = float(tm_loc.z)
    tm_vel_x = float(tm_vel.x)
    tm_vel_y = float(tm_vel.y)
    tm_vel_z = float(tm_vel.z)

    tm_ball_dist = math.hypot(float(ball_loc.x) - tm_loc_x, float(ball_loc.y) - tm_loc_y)
    my_ball_dist = math.hypot(float(ball_loc.x) - float(my_loc.x), float(ball_loc.y) - float(my_loc.y))
    tm_speed = math.hypot(tm_vel_x, tm_vel_y)

    # ── Approach dot ───────────────────────────────────────────────────
    to_ball_x = float(ball_loc.x) - tm_loc_x
    to_ball_y = float(ball_loc.y) - tm_loc_y
    to_ball_h = math.hypot(to_ball_x, to_ball_y)

    if to_ball_h > 1.0 and tm_speed > 1.0:
        approach_dot = (tm_vel_x * to_ball_x + tm_vel_y * to_ball_y) / (tm_speed * to_ball_h)
    else:
        approach_dot = 0.0

    approaching = approach_dot > approach_dot_threshold

    # ── Facing direction ───────────────────────────────────────────────
    try:
        facing_dot = _forward_dot_to_target(nearest_tm, ball_loc)
    except Exception:
        facing_dot = approach_dot

    tm_facing_ball = facing_dot > 0.5

    # ── Airborne / recovering ──────────────────────────────────────────
    tm_airborne = not tm_on_ground
    tm_recovering = tm_on_ground and tm_speed < 400.0 and facing_dot < 0.3

    # ── Goal-side ──────────────────────────────────────────────────────
    if my_team == 0:
        own_goal_y = -5120.0
    elif my_team == 1:
        own_goal_y = 5120.0
    else:
        own_goal_y = 0.0

    ball_to_goal = own_goal_y - float(ball_loc.y)
    tm_to_goal = own_goal_y - tm_loc_y
    if abs(ball_to_goal) > 1.0:
        tm_goal_side = (tm_to_goal / ball_to_goal) < 1.0 and abs(tm_to_goal) < abs(ball_to_goal)
    else:
        tm_goal_side = False
    tm_ball_side = not tm_goal_side

    # ── ETA to ball ────────────────────────────────────────────────────
    tm_eta = _estimate_eta(tm_ball_dist, tm_speed, tm_boost_val)

    # ── NEW v0.14: Receiving lane ──────────────────────────────────────
    if tm_loc_x > 400:
        receiving_lane = "right"
    elif tm_loc_x < -400:
        receiving_lane = "left"
    else:
        receiving_lane = "center"

    # ── NEW v0.14: Slot arrival ETA ────────────────────────────────────
    # Estimate ETA to a good "receiving slot" (midfield between ball and opp goal)
    if my_team == 0:
        opp_goal_y = 5120.0
    elif my_team == 1:
        opp_goal_y = -5120.0
    else:
        opp_goal_y = 0.0

    slot_y = (float(ball_loc.y) + opp_goal_y) * 0.5
    slot_dist = abs(tm_loc_y - slot_y)
    slot_arrival_eta = _estimate_eta(slot_dist, tm_speed, tm_boost_val)

    # ── NEW v0.14: Headroom (can jump soon) ────────────────────────────
    # Teammate has "headroom" if on ground with decent boost or already jumping
    tm_headroom = (tm_on_ground and tm_boost_val > 20.0) or tm_airborne

    # ── NEW v0.14: Commit stability ────────────────────────────────────
    # How stable is teammate's commitment to current trajectory?
    # High = locked in (fast + facing ball + approaching)
    # Low = turning away or slow
    commit_stability = 0.3
    if tm_speed > 800.0 and facing_dot > 0.7 and approaching:
        commit_stability = 0.9
    elif tm_speed > 500.0 and facing_dot > 0.5:
        commit_stability = 0.7
    elif tm_speed > 300.0 and approach_dot > 0.2:
        commit_stability = 0.5
    elif tm_recovering:
        commit_stability = 0.15

    # ── v0.15: Receive-window sync ──────────────────────────────────────
    # Predict teammate position at estimated ball arrival time
    ball_loc_x = float(ball_loc.x)
    ball_loc_y = float(ball_loc.y)
    ball_loc_z = float(ball_loc.z)

    # Rough pass travel time estimate (distance / speed heuristic)
    pass_dist_to_tm = math.hypot(ball_loc_x - tm_loc_x, ball_loc_y - tm_loc_y)
    pass_travel_time = pass_dist_to_tm / max(1500.0, 2000.0)  # assume ~1500-2000 uu/s pass speed

    predicted_tm_x = tm_loc_x + tm_vel_x * pass_travel_time
    predicted_tm_y = tm_loc_y + tm_vel_y * pass_travel_time
    predicted_tm_z = tm_loc_z  # assume stays grounded unless airborne

    predicted_tm_pos = Vec3(predicted_tm_x, predicted_tm_y, predicted_tm_z)

    # Angle viability: how well is teammate facing the ball arrival direction?
    # Use facing_dot as proxy for receive angle (already computed)
    receive_angle_viable = max(0.0, facing_dot)

    # Height matching
    expected_pass_z = ball_loc_z * 0.5 + 100  # rough estimate
    receive_height_ok = (
        (expected_pass_z < 300 and tm_on_ground) or    # ground pass, tm on ground
        (expected_pass_z < 600 and tm_headroom) or      # mid pass, tm can jump
        (tm_airborne and expected_pass_z > 300)          # high pass, tm in air
    )

    # Window open: composite check
    receive_window_open = (
        receive_angle_viable > 0.4
        and receive_height_ok
        and not tm_recovering
        and commit_stability > 0.4
        and tm_boost_val > 10
    )

    # ── Intent classification ──────────────────────────────────────────
    has_possession = tm_ball_dist < possession_distance or (tm_ball_dist < control_distance and tm_speed < control_speed)
    near_ball = tm_ball_dist < near_ball_distance
    closer_and_approaching = tm_ball_dist < my_ball_dist * 0.85 and approaching

    if has_possession:
        intent = "challenge"
        confidence = 0.85
    elif tm_ball_dist < 800.0 and tm_speed > 600.0 and approaching and tm_facing_ball:
        intent = "challenge"
        confidence = min(1.0, 0.55 + tm_speed / 4000.0)
    elif tm_recovering:
        intent = "recovering"
        confidence = 0.60
    elif near_ball and tm_speed > 200.0 and approach_dot > 0.15:
        intent = "challenge"
        confidence = min(0.75, 0.40 + tm_speed / 3000.0)
    elif tm_goal_side and tm_speed < 600.0 and not approaching:
        intent = "shadow"
        confidence = 0.50
    else:
        intent = "rotate"
        confidence = 0.35

    distance_to_me = math.hypot(float(my_loc.x) - tm_loc_x, float(my_loc.y) - tm_loc_y)

    # ── Behavior memory ────────────────────────────────────────────────
    mem = _teammate_memory
    if now > 0.0:
        if intent == "challenge" and confidence > 0.7 and not tm_goal_side and tm_ball_dist < 600.0:
            ball_vy = float(packet.game_ball.physics.velocity.y)
            ball_toward_own = (my_team == 0 and ball_vy < -800.0) or (my_team == 1 and ball_vy > 800.0)
            if ball_toward_own:
                mem.record(now, "overcommit")
        if tm_goal_side and tm_boost_val > 20.0 and tm_speed > 200.0:
            if len(mem._events) == 0 or (now - mem._events[-1].timestamp) > 2.0:
                mem.record(now, "reliable_cover")

    return TeammateIntent(
        teammate_index=nearest_tm_index,
        intent=intent,
        confidence=confidence,
        approach_dot=approach_dot,
        tm_ball_dist=tm_ball_dist,
        my_ball_dist=my_ball_dist,
        near_ball=near_ball,
        has_possession=has_possession,
        closer_and_approaching=closer_and_approaching,
        distance_to_me=distance_to_me,
        tm_boost=tm_boost_val,
        tm_airborne=tm_airborne,
        tm_recovering=tm_recovering,
        tm_goal_side=tm_goal_side,
        tm_ball_side=tm_ball_side,
        tm_facing_ball=tm_facing_ball,
        tm_eta_to_ball=tm_eta,
        tm_speed=tm_speed,
        reliability_score=mem.reliability_score,
        receiving_lane=receiving_lane,
        slot_arrival_eta=slot_arrival_eta,
        tm_headroom=tm_headroom,
        commit_stability=commit_stability,
        tm_pos=Vec3(tm_loc_x, tm_loc_y, tm_loc_z),
        tm_vel=Vec3(tm_vel_x, tm_vel_y, tm_vel_z),
        # v0.15
        receive_window_open=receive_window_open,
        receive_angle_viable=receive_angle_viable,
        receive_height_ok=receive_height_ok,
        predicted_tm_pos_at_arrival=predicted_tm_pos,
    )
