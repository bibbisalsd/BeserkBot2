"""BrainXArk v0.13 – 2s role model: first man / second man / last man / recovery."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional


class Role:
    FIRST_MAN_PRESS = "FIRST_MAN_PRESS"
    SECOND_MAN_SUPPORT = "SECOND_MAN_SUPPORT"
    SECOND_MAN_COVER = "SECOND_MAN_COVER"
    LAST_MAN_EMERGENCY = "LAST_MAN_EMERGENCY"
    RECOVERY = "RECOVERY"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class RoleState:
    role: str = Role.UNKNOWN
    is_first_man: bool = False
    is_last_man: bool = False
    teammate_covering: bool = False     # tm is goal-side and able
    counter_risk: float = 0.0          # 0.0 = safe, 1.0 = extreme


def _dist2d(a: Any, b: Any) -> float:
    return math.hypot(float(a.x) - float(b.x), float(a.y) - float(b.y))


def infer_role(
    packet: Any,
    player_index: int,
    game_team: Optional[int] = None,
    cover_angle_threshold: float = 0.35,
) -> RoleState:
    cars = getattr(packet, "game_cars", None)
    if not cars or player_index < 0 or player_index >= len(cars):
        return RoleState()

    my_car = cars[player_index]
    my_team = game_team if game_team is not None else getattr(my_car, "team", None)

    ball_loc = packet.game_ball.physics.location
    ball_vel = packet.game_ball.physics.velocity
    my_loc = my_car.physics.location
    my_vel = my_car.physics.velocity
    my_speed = math.hypot(float(my_vel.x), float(my_vel.y))

    # Own goal Y
    if my_team == 0:
        own_goal_y = -5120.0
    elif my_team == 1:
        own_goal_y = 5120.0
    else:
        own_goal_y = 0.0

    my_ball_dist = _dist2d(my_loc, ball_loc)

    # Distance from own goal
    my_goal_dist = abs(float(my_loc.y) - own_goal_y)
    ball_goal_dist = abs(float(ball_loc.y) - own_goal_y)

    # Am I closer to own goal than ball? (goal-side)
    my_goal_side = my_goal_dist < ball_goal_dist

    # ── Find teammate ──────────────────────────────────────────────────
    tm_car = None
    for i, car in enumerate(cars):
        if i == player_index or getattr(car, "team", None) != my_team:
            continue
        tm_car = car
        break

    if tm_car is None:
        # Solo (1v1 or tm disconnected) → always first man
        return RoleState(
            role=Role.FIRST_MAN_PRESS,
            is_first_man=True,
            is_last_man=True,
            teammate_covering=False,
            counter_risk=0.5,
        )

    tm_loc = tm_car.physics.location
    tm_vel = tm_car.physics.velocity
    tm_speed = math.hypot(float(tm_vel.x), float(tm_vel.y))
    tm_boost = float(getattr(tm_car, "boost", 0.0))
    tm_on_ground = bool(getattr(tm_car, "has_wheel_contact", True))

    tm_ball_dist = _dist2d(tm_loc, ball_loc)
    tm_goal_dist = abs(float(tm_loc.y) - own_goal_y)
    tm_goal_side = tm_goal_dist < ball_goal_dist

    # ── Who is closer to ball? ─────────────────────────────────────────
    i_am_closer = my_ball_dist < tm_ball_dist

    # ── Is teammate covering? (goal-side, decent speed/boost, on ground) ─
    # Require teammate to have reasonable alignment between own-goal line and ball line.
    threshold = max(-1.0, min(1.0, float(cover_angle_threshold)))
    to_goal_x = -float(tm_loc.x)
    to_goal_y = own_goal_y - float(tm_loc.y)
    to_ball_x = float(ball_loc.x) - float(tm_loc.x)
    to_ball_y = float(ball_loc.y) - float(tm_loc.y)
    goal_len = math.hypot(to_goal_x, to_goal_y)
    ball_len = math.hypot(to_ball_x, to_ball_y)
    if goal_len > 1.0 and ball_len > 1.0:
        cover_alignment = (to_goal_x * to_ball_x + to_goal_y * to_ball_y) / (goal_len * ball_len)
    else:
        cover_alignment = 1.0

    tm_covering = (
        tm_goal_side
        and tm_on_ground
        and (tm_boost > 12.0 or tm_speed > 300.0)
        and cover_alignment >= threshold
    )

    # ── Am I last man? ─────────────────────────────────────────────────
    # Last man = I'm closer to own goal than teammate AND teammate is not covering
    i_am_last_man = my_goal_dist < tm_goal_dist and not tm_covering

    # Also last man if teammate is clearly ahead of ball and I'm the only one back
    if not i_am_last_man and not tm_goal_side and my_goal_side:
        i_am_last_man = True

    # ── Am I recovering? ───────────────────────────────────────────────
    on_ground = bool(getattr(my_car, "has_wheel_contact", True))
    recovering = on_ground and my_speed < 350.0 and my_ball_dist > 1500.0

    # ── Counter-risk score ─────────────────────────────────────────────
    # How dangerous is it if we commit right now?
    counter_risk = 0.0

    # Ball heading toward our goal?
    if my_team == 0:
        ball_toward_own = float(ball_vel.y) < -500.0
    elif my_team == 1:
        ball_toward_own = float(ball_vel.y) > 500.0
    else:
        ball_toward_own = False

    if ball_toward_own:
        counter_risk += 0.35

    # No one covering behind ball?
    if not tm_covering and not my_goal_side:
        counter_risk += 0.30

    # Both cars ahead of ball = dangerous
    if not my_goal_side and not tm_goal_side:
        counter_risk += 0.25

    # Teammate recovering / slow
    if tm_speed < 300.0 and not tm_goal_side:
        counter_risk += 0.15

    counter_risk = max(0.0, min(1.0, counter_risk))

    # ── Assign role ────────────────────────────────────────────────────
    if recovering:
        role = Role.RECOVERY
    elif i_am_last_man:
        role = Role.LAST_MAN_EMERGENCY
    elif i_am_closer:
        role = Role.FIRST_MAN_PRESS
    elif tm_covering:
        role = Role.SECOND_MAN_SUPPORT
    else:
        role = Role.SECOND_MAN_COVER

    return RoleState(
        role=role,
        is_first_man=(role == Role.FIRST_MAN_PRESS),
        is_last_man=i_am_last_man,
        teammate_covering=tm_covering,
        counter_risk=counter_risk,
    )
