"""BrainXArk v0.15 – geometry helpers: collision-aware ball prediction, shot cones, lane scoring, wall specialization."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional, Tuple

# ── Rocket League arena constants ──────────────────────────────────────
ARENA_HALF_X = 4096.0
ARENA_HALF_Y = 5120.0
GOAL_HALF_WIDTH = 892.755   # half-width of goal opening
GOAL_HEIGHT = 642.775
GRAVITY = -650.0            # uu/s^2

# ── v0.15 collision constants ─────────────────────────────────────────
BALL_RADIUS = 93.15
CEILING_HEIGHT = 2044.0
FLOOR_DAMPING = 0.6
WALL_DAMPING = 0.6
CEILING_DAMPING = 0.4
CORNER_DAMPING = 0.5
FLOOR_FRICTION = 0.65
CORNER_RADIUS = 520.0       # approximate corner rounding radius
BALL_DRAG_K = 0.0305        # linear air drag coefficient (1/s) – RL physics

# Goal centers (x, y, z)
BLUE_GOAL_CENTER = (0.0, -5120.0, GOAL_HEIGHT / 2.0)
ORANGE_GOAL_CENTER = (0.0, 5120.0, GOAL_HEIGHT / 2.0)


# ── Vec3 helpers ───────────────────────────────────────────────────────

@dataclass
class Vec3:
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    def __add__(self, o: "Vec3") -> "Vec3":
        return Vec3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o: "Vec3") -> "Vec3":
        return Vec3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, s: float) -> "Vec3":
        return Vec3(self.x * s, self.y * s, self.z * s)

    def length(self) -> float:
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def length2d(self) -> float:
        return math.hypot(self.x, self.y)

    def normalized(self) -> "Vec3":
        m = self.length()
        if m < 1e-6:
            return Vec3()
        return Vec3(self.x / m, self.y / m, self.z / m)

    def dot(self, o: "Vec3") -> float:
        return self.x * o.x + self.y * o.y + self.z * o.z

    def dot2d(self, o: "Vec3") -> float:
        return self.x * o.x + self.y * o.y

    @staticmethod
    def from_packet(obj: Any) -> "Vec3":
        return Vec3(float(obj.x), float(obj.y), float(obj.z))


def forward_from_rotation(rot: Any) -> Vec3:
    """Car forward vector from Rocket League rotation (pitch, yaw, roll)."""
    cp = math.cos(rot.pitch)
    cy = math.cos(rot.yaw)
    sy = math.sin(rot.yaw)
    sp = math.sin(rot.pitch)
    return Vec3(cp * cy, cp * sy, sp)


# ── Ball prediction (simple gravity, no bounce) ───────────────────────

@dataclass(frozen=True)
class BallPrediction:
    """Short-horizon predicted ball position/velocity at time t."""
    pos: Vec3
    vel: Vec3
    t: float


def predict_ball(pos: Vec3, vel: Vec3, dt: float) -> BallPrediction:
    """Simple ballistic prediction (gravity only, no arena clamp)."""
    new_pos = Vec3(
        pos.x + vel.x * dt,
        pos.y + vel.y * dt,
        max(93.0, pos.z + vel.z * dt + 0.5 * GRAVITY * dt * dt),  # ball radius ~93
    )
    new_vel = Vec3(vel.x, vel.y, vel.z + GRAVITY * dt)
    return BallPrediction(pos=new_pos, vel=new_vel, t=dt)


def predict_ball_trajectory(pos: Vec3, vel: Vec3, horizon: float = 0.6, steps: int = 6,
                            collision_aware: bool = True) -> list[BallPrediction]:
    """Return a sequence of predicted ball states over `horizon` seconds.

    When *collision_aware* is True (default, v0.15), uses arena-collision
    step simulation instead of pure gravity.
    """
    if not collision_aware:
        dt = horizon / max(steps, 1)
        result = []
        for i in range(1, steps + 1):
            result.append(predict_ball(pos, vel, dt * i))
        return result

    # Collision-aware: step-simulate with bounce handling
    dt = horizon / max(steps, 1)
    result: list[BallPrediction] = []
    cur_pos = Vec3(pos.x, pos.y, pos.z)
    cur_vel = Vec3(vel.x, vel.y, vel.z)

    # Adaptive substep count: more substeps for fast balls (from SSLSENv15)
    speed = vel.length()
    adaptive_substeps = max(4, min(12, int(speed / 300)))

    for i in range(1, steps + 1):
        bp = _step_ball_with_collision(cur_pos, cur_vel, dt, substeps=adaptive_substeps)
        cur_pos = bp.pos
        cur_vel = bp.vel
        result.append(BallPrediction(pos=Vec3(cur_pos.x, cur_pos.y, cur_pos.z),
                                     vel=Vec3(cur_vel.x, cur_vel.y, cur_vel.z),
                                     t=dt * i))
    return result


# ── v0.15 collision-aware ball prediction ─────────────────────────────

def _in_goal_opening(x: float, y: float, z: float) -> bool:
    """True if position is inside a goal opening (ball can pass through)."""
    return abs(x) < GOAL_HALF_WIDTH and z < GOAL_HEIGHT and abs(y) >= ARENA_HALF_Y - BALL_RADIUS * 2


def _is_corner(x: float, y: float) -> bool:
    """True if position is in the rounded corner region of the arena."""
    # Corners are where both x and y are near their limits
    dx = abs(x) - (ARENA_HALF_X - CORNER_RADIUS)
    dy = abs(y) - (ARENA_HALF_Y - CORNER_RADIUS)
    return dx > 0 and dy > 0


def _step_ball_with_collision(pos: Vec3, vel: Vec3, dt: float, substeps: int = 4) -> BallPrediction:
    """Advance ball by *dt* with arena collision handling.

    Uses *substeps* mini-steps for accuracy.  Handles floor, walls,
    backboard, ceiling, and approximate corner rounding.
    """
    sub_dt = dt / max(substeps, 1)
    px, py, pz = pos.x, pos.y, pos.z
    vx, vy, vz = vel.x, vel.y, vel.z

    for _ in range(substeps):
        # 1. Linear air drag (k=0.0305/s)
        drag_factor = 1.0 - BALL_DRAG_K * sub_dt
        vx *= drag_factor
        vy *= drag_factor
        vz *= drag_factor

        # 2. Gravity
        vz += GRAVITY * sub_dt

        # 3. Advance position
        px += vx * sub_dt
        py += vy * sub_dt
        pz += vz * sub_dt

        # 4. Floor bounce
        if pz < BALL_RADIUS:
            pz = BALL_RADIUS
            vz = -vz * FLOOR_DAMPING
            vx *= FLOOR_FRICTION
            vy *= FLOOR_FRICTION

        # 5. Ceiling bounce
        if pz > CEILING_HEIGHT - BALL_RADIUS:
            pz = CEILING_HEIGHT - BALL_RADIUS
            vz = -vz * CEILING_DAMPING

        # 6. Corner handling (must check before flat walls)
        if _is_corner(px, py):
            # Approximate: reflect off corner normal (center of arena → ball direction)
            cx = ARENA_HALF_X - CORNER_RADIUS if px > 0 else -(ARENA_HALF_X - CORNER_RADIUS)
            cy = ARENA_HALF_Y - CORNER_RADIUS if py > 0 else -(ARENA_HALF_Y - CORNER_RADIUS)
            nx = px - cx
            ny = py - cy
            nl = math.hypot(nx, ny)
            if nl > 1e-6 and nl > CORNER_RADIUS - BALL_RADIUS:
                nx /= nl
                ny /= nl
                # Clamp position to corner surface
                px = cx + nx * (CORNER_RADIUS - BALL_RADIUS)
                py = cy + ny * (CORNER_RADIUS - BALL_RADIUS)
                # Reflect velocity along corner normal
                v_dot_n = vx * nx + vy * ny
                if v_dot_n > 0:  # moving outward (into corner)
                    vx -= (1.0 + CORNER_DAMPING) * v_dot_n * nx
                    vy -= (1.0 + CORNER_DAMPING) * v_dot_n * ny
        else:
            # 7. Side wall bounce (flat)
            wall_x_limit = ARENA_HALF_X - BALL_RADIUS
            if px > wall_x_limit:
                px = wall_x_limit
                vx = -abs(vx) * WALL_DAMPING
            elif px < -wall_x_limit:
                px = -wall_x_limit
                vx = abs(vx) * WALL_DAMPING

            # 8. Back wall / backboard bounce
            wall_y_limit = ARENA_HALF_Y - BALL_RADIUS
            if abs(py) > wall_y_limit:
                if _in_goal_opening(px, py, pz):
                    pass  # Ball enters goal – no bounce
                else:
                    if py > wall_y_limit:
                        py = wall_y_limit
                        vy = -abs(vy) * WALL_DAMPING
                    elif py < -wall_y_limit:
                        py = -wall_y_limit
                        vy = abs(vy) * WALL_DAMPING

    return BallPrediction(pos=Vec3(px, py, pz), vel=Vec3(vx, vy, vz), t=dt)


def predict_ball_collision(pos: Vec3, vel: Vec3, dt: float, substeps: int = 4) -> BallPrediction:
    """Single-step collision-aware ball prediction (convenience wrapper)."""
    return _step_ball_with_collision(pos, vel, dt, substeps)


def predict_ball_at_height(pos: Vec3, vel: Vec3, target_z: float,
                           horizon: float = 1.0, steps: int = 16) -> Tuple[float, Vec3]:
    """Return (time, ball_pos) when ball crosses *target_z*.

    Useful for aerial timing.  Returns (horizon, last_pos) if never reached.
    """
    dt = horizon / max(steps, 1)
    cur_pos = Vec3(pos.x, pos.y, pos.z)
    cur_vel = Vec3(vel.x, vel.y, vel.z)
    prev_z = cur_pos.z
    for i in range(1, steps + 1):
        bp = _step_ball_with_collision(cur_pos, cur_vel, dt)
        cur_pos = bp.pos
        cur_vel = bp.vel
        # Crossed target height?
        if (prev_z < target_z <= cur_pos.z) or (prev_z > target_z >= cur_pos.z):
            return dt * i, Vec3(cur_pos.x, cur_pos.y, cur_pos.z)
        prev_z = cur_pos.z
    return horizon, Vec3(cur_pos.x, cur_pos.y, cur_pos.z)


def is_ball_heading_to_wall(pos: Vec3, vel: Vec3) -> Tuple[bool, str]:
    """Check if ball will hit a wall soon.  Returns (True, wall_name) or (False, 'none').

    wall_name: 'left' | 'right' | 'back_blue' | 'back_orange' | 'ceiling' | 'none'
    """
    # Check within ~0.3s travel
    horizon = 0.3
    future_x = pos.x + vel.x * horizon
    future_y = pos.y + vel.y * horizon
    future_z = pos.z + vel.z * horizon + 0.5 * GRAVITY * horizon * horizon

    limit_x = ARENA_HALF_X - BALL_RADIUS
    limit_y = ARENA_HALF_Y - BALL_RADIUS

    if future_x > limit_x and vel.x > 200:
        return True, "right"
    if future_x < -limit_x and vel.x < -200:
        return True, "left"
    if future_y > limit_y and vel.y > 200:
        return True, "back_orange"
    if future_y < -limit_y and vel.y < -200:
        return True, "back_blue"
    if future_z > CEILING_HEIGHT - BALL_RADIUS and vel.z > 200:
        return True, "ceiling"
    return False, "none"


# ── Trajectory danger score (from SSLSENv15 FieldAwareness) ───────────

def trajectory_danger_score(
    ball_pos: Vec3,
    ball_vel: Vec3,
    own_goal_y: float,
    horizon: float = 0.8,
    steps: int = 10,
) -> float:
    """0.0–1.0 danger score based on how many trajectory points threaten our goal.

    Samples the ball's predicted path and scores each point by proximity to our
    goal mouth.  More nuanced than a simple ``ball_speed_toward_own`` check —
    captures curved, bounced, and deflected trajectories that scalar speed misses.

    Port of ``_FieldAwareness._build_trajectory().danger_score`` from SSLSENv15.
    """
    traj = predict_ball_trajectory(ball_pos, ball_vel, horizon=horizon, steps=steps,
                                   collision_aware=True)
    if not traj:
        return 0.0

    danger_sum = 0.0
    for bp in traj:
        # How close is this point to the goal opening (x within posts)?
        goal_x_threat = max(0.0, 1.0 - abs(bp.pos.x) / GOAL_HALF_WIDTH)
        # How close is this point to the back wall where our goal is?
        goal_y_close = max(0.0, 1.0 - abs(bp.pos.y - own_goal_y) / 800.0)
        # Only dangerous if below crossbar height
        goal_z_ok = 1.0 if bp.pos.z < GOAL_HEIGHT + 100.0 else 0.0
        danger_sum += goal_x_threat * goal_y_close * goal_z_ok

    return max(0.0, min(1.0, danger_sum / max(len(traj), 1)))


# ── Contact time estimation ────────────────────────────────────────────

def estimate_next_touch_time(
    car_pos: Vec3,
    car_vel: Vec3,
    ball_pos: Vec3,
    ball_vel: Vec3,
    boost: float,
    horizon: float = 0.6,
    steps: int = 8,
    collision_aware: bool = True,
) -> Tuple[float, Vec3, float]:
    """Estimate time to next contact and predicted ball position at that time.

    Returns (seconds_until_touch, predicted_ball_pos, eta_confidence).
    eta_confidence: 1.0 = high confidence, lower for multi-bounce / far-horizon.
    If no contact expected within horizon, returns (horizon, last_prediction, 0.0).
    """
    dt = horizon / max(steps, 1)

    # Step-simulate ball for collision-aware mode
    cur_pos = Vec3(ball_pos.x, ball_pos.y, ball_pos.z)
    cur_vel = Vec3(ball_vel.x, ball_vel.y, ball_vel.z)
    bounce_count = 0

    for i in range(1, steps + 1):
        t = dt * i

        if collision_aware:
            bp = _step_ball_with_collision(cur_pos, cur_vel, dt)
            # Track bounces for confidence
            if (bp.vel.x * cur_vel.x < 0 or bp.vel.y * cur_vel.y < 0
                    or bp.vel.z * cur_vel.z < -100):
                bounce_count += 1
            cur_pos = bp.pos
            cur_vel = bp.vel
            ball_at_t = bp.pos
        else:
            bp_old = predict_ball(ball_pos, ball_vel, t)
            ball_at_t = bp_old.pos

        # Simple car travel estimate (assume boost gives 30% effective speed gain)
        car_speed = car_vel.length()
        eff_speed = max(car_speed, 600.0)
        if boost > 20.0:
            eff_speed = max(eff_speed, eff_speed * 1.25)
        car_reach_dist = eff_speed * t

        car_to_ball = (ball_at_t - car_pos).length()
        if car_to_ball <= car_reach_dist + 180.0:  # 180 = approximate car+ball radius
            # Confidence: 1.0 baseline, reduced by bounces and late horizon
            confidence = max(0.1, 1.0 - bounce_count * 0.2 - (t / horizon) * 0.3)
            return t, ball_at_t, confidence

    if collision_aware:
        return horizon, Vec3(cur_pos.x, cur_pos.y, cur_pos.z), 0.0
    last_bp = predict_ball(ball_pos, ball_vel, horizon)
    return horizon, last_bp.pos, 0.0


# ── Target / lane definitions ──────────────────────────────────────────

@dataclass(frozen=True)
class ShotTarget:
    """A candidate target for a shot or pass."""
    name: str           # "far_post" | "near_post" | "backboard" | "high_center" | "slot_pass" | "soft_center"
    point: Vec3         # 3D target point
    category: str       # "shot" | "pass"


def get_shot_targets(game_team: int, ball_pos: Vec3) -> list[ShotTarget]:
    """Return candidate shot/pass targets for the given team."""
    if game_team == 0:
        goal_y = ORANGE_GOAL_CENTER[1]
    elif game_team == 1:
        goal_y = BLUE_GOAL_CENTER[1]
    else:
        return []

    # Determine near/far post relative to ball X position
    if ball_pos.x > 0:
        near_post_x = GOAL_HALF_WIDTH * 0.7
        far_post_x = -GOAL_HALF_WIDTH * 0.7
    else:
        near_post_x = -GOAL_HALF_WIDTH * 0.7
        far_post_x = GOAL_HALF_WIDTH * 0.7

    targets = [
        ShotTarget("far_post", Vec3(far_post_x, goal_y, GOAL_HEIGHT * 0.4), "shot"),
        ShotTarget("near_post", Vec3(near_post_x, goal_y, GOAL_HEIGHT * 0.4), "shot"),
        ShotTarget("high_center", Vec3(0.0, goal_y, GOAL_HEIGHT * 0.75), "shot"),
        ShotTarget("backboard", Vec3(0.0, goal_y * 0.92, GOAL_HEIGHT * 1.2), "shot"),
    ]

    # ── v0.15: Wall bank shot ────────────────────────────────────────
    if abs(ball_pos.x) > 2000:  # ball near sideline
        bank_side = 1.0 if ball_pos.x > 0 else -1.0
        targets.append(ShotTarget(
            "wall_bank_far",
            Vec3(bank_side * ARENA_HALF_X * 0.95, goal_y * 0.85, 400.0),
            "shot",
        ))

    # ── v0.15: Backboard self-pass / double-touch ────────────────────
    targets.append(ShotTarget(
        "backboard_self",
        Vec3(ball_pos.x * 0.3, goal_y * 0.95, GOAL_HEIGHT * 1.1),
        "shot",
    ))

    return targets


def get_pass_targets(
    game_team: int,
    ball_pos: Vec3,
    tm_pos: Optional[Vec3] = None,
    tm_vel: Optional[Vec3] = None,
) -> list[ShotTarget]:
    """Return pass-target candidates based on teammate position."""
    targets = []

    if game_team == 0:
        goal_y = ORANGE_GOAL_CENTER[1]
    elif game_team == 1:
        goal_y = BLUE_GOAL_CENTER[1]
    else:
        return targets

    # Backboard pass
    targets.append(ShotTarget("backboard_pass", Vec3(0.0, goal_y * 0.88, 500.0), "pass"))

    # Soft center to mid-field (between ball and goal)
    center_y = (ball_pos.y + goal_y) * 0.5
    targets.append(ShotTarget("soft_center", Vec3(0.0, center_y, 350.0), "pass"))

    if tm_pos is not None:
        # Slot pass: ahead of teammate in their driving direction
        if tm_vel is not None and tm_vel.length2d() > 100.0:
            lead = tm_vel.normalized() * 400.0
            slot = tm_pos + lead
            targets.append(ShotTarget("slot_pass", Vec3(slot.x, slot.y, max(150.0, slot.z)), "pass"))

    # ── v0.15: Corner bounce pass ────────────────────────────────────
    corner_x = ARENA_HALF_X * 0.85 * (1.0 if ball_pos.x > 0 else -1.0)
    targets.append(ShotTarget("corner_bounce", Vec3(corner_x, goal_y * 0.75, 200.0), "pass"))

    # ── v0.15: Sidewall carry continuation ───────────────────────────
    if abs(ball_pos.x) > 2500:
        wall_side = 1.0 if ball_pos.x > 0 else -1.0
        targets.append(ShotTarget(
            "wall_carry",
            Vec3(wall_side * ARENA_HALF_X * 0.9, ball_pos.y + 1000.0, 400.0),
            "pass",
        ))

    return targets


# ── v0.15: Wall-play helpers ──────────────────────────────────────

def is_wall_play(ball_pos: Vec3, threshold: float = 500.0) -> bool:
    """True if ball is close enough to a wall for wall-play logic."""
    return (abs(ball_pos.x) > ARENA_HALF_X - threshold
            or abs(ball_pos.y) > ARENA_HALF_Y - threshold)


def wall_bounce_target(
    ball_pos: Vec3,
    ball_vel: Vec3,
    game_team: int,
    horizon: float = 0.4,
) -> Optional[ShotTarget]:
    """Predict where ball will go after wall bounce, return as target."""
    bp = _step_ball_with_collision(ball_pos, ball_vel, horizon, substeps=6)
    # If velocity direction changed (bounce happened), use post-bounce position
    if (bp.vel.x * ball_vel.x < 0 or bp.vel.y * ball_vel.y < 0):
        return ShotTarget("wall_bounce_read", bp.pos, "shot")
    return None


def ceiling_drop_risk(ball_pos: Vec3, ball_vel: Vec3) -> float:
    """0-1 risk that ball is coming off ceiling into danger zone."""
    if ball_pos.z > 1800 and ball_vel.z < -200:
        return min(1.0, (ball_pos.z - 1500) / 500.0)
    return 0.0


def wall_pinch_risk(
    ball_pos: Vec3,
    car_pos: Vec3,
    opp_positions: list,
) -> float:
    """0-1 risk of getting pinched on the wall by an opponent."""
    if abs(ball_pos.x) < ARENA_HALF_X - 600:
        return 0.0  # not a wall play
    ball_side = 1 if ball_pos.x > 0 else -1
    for opp in opp_positions:
        opp_x = opp.x if hasattr(opp, "x") else 0.0
        opp_y = opp.y if hasattr(opp, "y") else 0.0
        # Opponent on same wall side and close vertically
        if (opp_x * ball_side > ARENA_HALF_X - 800
                and abs(opp_y - ball_pos.y) < 1000):
            return min(1.0, 1.0 - abs(opp_x * ball_side - abs(ball_pos.x)) / 800.0)
    return 0.0


# ── Cone / alignment scoring ──────────────────────────────────────────

def shot_alignment(ball_pos: Vec3, car_pos: Vec3, target: Vec3) -> float:
    """Score 0-1 how well car→ball→target forms a clean line.

    1.0 = perfect alignment, 0.0 = perpendicular or behind.
    """
    car_to_ball = (ball_pos - car_pos).normalized()
    ball_to_target = (target - ball_pos).normalized()
    dot = car_to_ball.dot(ball_to_target)
    return max(0.0, dot)


def goal_opening_angle(ball_pos: Vec3, goal_center: Vec3) -> float:
    """Rough "open net" fraction: wider angle from ball = more open.

    Returns 0..1.
    """
    to_goal = goal_center - ball_pos
    dist = to_goal.length2d()
    if dist < 1.0:
        return 1.0
    # Angle subtended by goal opening from ball's position
    half_angle = math.atan2(GOAL_HALF_WIDTH, dist)
    # Normalize: ~45° fully open = 1.0
    return min(1.0, half_angle / (math.pi / 4.0))


def lane_contested(
    ball_pos: Vec3,
    target: Vec3,
    opp_positions: list[Vec3],
    threshold_dist: float = 600.0,
) -> float:
    """0.0 = lane clear, 1.0 = lane fully blocked.

    Checks how close opponents are to the ball→target line.
    """
    line = target - ball_pos
    line_len = line.length()
    if line_len < 1.0:
        return 0.0
    line_n = line.normalized()

    max_block = 0.0
    for opp in opp_positions:
        to_opp = opp - ball_pos
        proj = to_opp.dot(line_n)
        if proj < 0 or proj > line_len:
            continue  # opponent is behind ball or past target
        # Perpendicular distance from line
        perp_sq = to_opp.dot(to_opp) - proj * proj
        perp = math.sqrt(max(0.0, perp_sq))
        if perp < threshold_dist:
            block = 1.0 - (perp / threshold_dist)
            max_block = max(max_block, block)

    return max_block


# ── Composite target scorer ───────────────────────────────────────────

@dataclass(frozen=True)
class TargetScore:
    target: ShotTarget
    alignment: float
    open_angle: float
    lane_block: float
    composite: float


def score_targets(
    car_pos: Vec3,
    ball_pos: Vec3,
    game_team: int,
    opp_positions: list[Vec3],
    tm_pos: Optional[Vec3] = None,
    tm_vel: Optional[Vec3] = None,
    shot_weight: float = 1.0,
    pass_weight: float = 0.8,
) -> list[TargetScore]:
    """Score all candidate targets, return sorted best-first."""
    shots = get_shot_targets(game_team, ball_pos)
    passes = get_pass_targets(game_team, ball_pos, tm_pos, tm_vel)
    all_targets = shots + passes

    if game_team == 0:
        gc = Vec3(*ORANGE_GOAL_CENTER)
    elif game_team == 1:
        gc = Vec3(*BLUE_GOAL_CENTER)
    else:
        gc = Vec3()

    results = []
    for t in all_targets:
        align = shot_alignment(ball_pos, car_pos, t.point)
        opening = goal_opening_angle(ball_pos, gc) if t.category == "shot" else 0.5
        block = lane_contested(ball_pos, t.point, opp_positions)

        weight = shot_weight if t.category == "shot" else pass_weight
        composite = weight * (align * 0.4 + opening * 0.25 + (1.0 - block) * 0.35)
        results.append(TargetScore(target=t, alignment=align, open_angle=opening, lane_block=block, composite=composite))

    results.sort(key=lambda s: s.composite, reverse=True)
    return results
