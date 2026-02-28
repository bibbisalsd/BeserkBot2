"""BrainXArk v0.15 – opponent awareness with defender lanes, archetype profiling, and formation reads."""

from __future__ import annotations

import collections
import math
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional

try:
    from .geometry import Vec3
except Exception:
    from geometry import Vec3


# ── v0.15: Opponent archetype profiling ──────────────────────────────

@dataclass
class OpponentProfile:
    """Per-opponent behavioral profile, updated match-local via slow EWMA."""
    insta_challenger_score: float = 0.0    # rushes ball immediately
    shadow_faker_score: float = 0.0        # looks passive but intercepts
    prejumper_score: float = 0.0           # jumps early for aerials
    backboard_camper_score: float = 0.0    # camps backboard for clears
    demo_chaser_score: float = 0.0         # targets cars not ball
    boost_starver_score: float = 0.0       # steals boost pads

    # v0.15: Per-height aerial tendency tracking (from SSLSENv15 OpponentProfiler)
    # Tracks EWMA of aerial attempt rate at low/mid/high ball heights.
    aerial_tendency_low: float = 0.0       # ball < 300 uu
    aerial_tendency_mid: float = 0.0       # 300–800 uu
    aerial_tendency_high: float = 0.0      # > 800 uu

    @property
    def primary_archetype(self) -> str:
        scores = {
            "insta_challenger": self.insta_challenger_score,
            "shadow_faker": self.shadow_faker_score,
            "prejumper": self.prejumper_score,
            "backboard_camper": self.backboard_camper_score,
            "demo_chaser": self.demo_chaser_score,
            "boost_starver": self.boost_starver_score,
        }
        best = max(scores, key=lambda k: scores[k])
        return best if scores[best] > 0.3 else "unknown"

    def aerial_tendency_at(self, ball_z: float) -> float:
        """Return aerial tendency for the given ball height bucket."""
        if ball_z < 300.0:
            return self.aerial_tendency_low
        elif ball_z < 800.0:
            return self.aerial_tendency_mid
        else:
            return self.aerial_tendency_high


@dataclass
class _ProfileEvent:
    timestamp: float
    event: str


class OpponentMemory:
    """Tracks opponent behavior patterns for archetype classification."""

    def __init__(self, max_events: int = 100, alpha: float = 0.05) -> None:
        self._profiles: Dict[int, OpponentProfile] = {}  # keyed by car index
        self._events: Deque[_ProfileEvent] = collections.deque(maxlen=max_events)
        self._alpha = alpha
        self._demo_warnings: Dict[int, bool] = {}  # opp_index → demo warning active

    def update(
        self,
        opp_index: int,
        now: float,
        opp_data: dict,
        ball_loc: Any,
        my_loc: Any,
    ) -> None:
        """Call each tick for each opponent. Updates profile scores via slow EWMA."""
        p = self._profiles.setdefault(opp_index, OpponentProfile())
        a = self._alpha
        inv = 1.0 - a

        # Insta-challenger: high speed toward ball when close
        if opp_data["dist"] < 1500 and opp_data["challenge_angle"] > 0.7 and opp_data["speed"] > 1000:
            p.insta_challenger_score = a * 1.0 + inv * p.insta_challenger_score
        else:
            p.insta_challenger_score = inv * p.insta_challenger_score

        # Shadow faker: far from ball, low speed, but good positioning (not behind play)
        if opp_data["dist"] > 2000 and opp_data["speed"] < 500 and not opp_data["behind_play"]:
            p.shadow_faker_score = a * 1.0 + inv * p.shadow_faker_score
        else:
            p.shadow_faker_score = inv * p.shadow_faker_score

        # Prejumper: airborne when ball is still high and far
        if opp_data["airborne"] and opp_data["z"] > 300 and opp_data["dist"] > 800:
            p.prejumper_score = a * 1.0 + inv * p.prejumper_score
        else:
            p.prejumper_score = inv * p.prejumper_score

        # Backboard camper: near own backboard area, not approaching ball
        if opp_data["dist"] > 2500 and abs(opp_data["y"]) > 4000 and opp_data["challenge_angle"] < 0.2:
            p.backboard_camper_score = a * 1.0 + inv * p.backboard_camper_score
        else:
            p.backboard_camper_score = inv * p.backboard_camper_score

        # Demo chaser: heading toward our car, not ball
        car_dx = float(my_loc.x) - opp_data["x"]
        car_dy = float(my_loc.y) - opp_data["y"]
        car_dist = math.hypot(car_dx, car_dy)
        if car_dist < 1000 and opp_data["speed"] > 1200 and opp_data["dist"] > 1500:
            p.demo_chaser_score = a * 1.0 + inv * p.demo_chaser_score
            # Demo warning: heading at us fast
            self._demo_warnings[opp_index] = True
        else:
            p.demo_chaser_score = inv * p.demo_chaser_score
            self._demo_warnings[opp_index] = False

        # Boost starver: far from ball + fast movement (likely boost hunting)
        if opp_data["dist"] > 3000 and opp_data["speed"] > 800:
            p.boost_starver_score = a * 0.5 + inv * p.boost_starver_score
        else:
            p.boost_starver_score = inv * p.boost_starver_score

        # v0.15: Aerial tendency per height (from SSLSENv15 OpponentProfiler)
        # Track whether opponent goes airborne at different ball heights.
        ball_z = float(getattr(ball_loc, "z", 0.0))
        is_aerial_attempt = opp_data["airborne"] and opp_data["z"] > 200 and opp_data["dist"] < 2000
        aerial_signal = 1.0 if is_aerial_attempt else 0.0
        if ball_z < 300.0:
            p.aerial_tendency_low = a * aerial_signal + inv * p.aerial_tendency_low
        elif ball_z < 800.0:
            p.aerial_tendency_mid = a * aerial_signal + inv * p.aerial_tendency_mid
        else:
            p.aerial_tendency_high = a * aerial_signal + inv * p.aerial_tendency_high

    def get_profile(self, opp_index: int) -> OpponentProfile:
        return self._profiles.get(opp_index, OpponentProfile())

    def demo_warning(self, opp_index: int) -> bool:
        """True if opponent is actively heading toward us (demo threat)."""
        return self._demo_warnings.get(opp_index, False)

    def tendency_summary(self) -> str:
        """Match-end summary of opponent tendencies."""
        parts = []
        for idx in sorted(self._profiles):
            p = self._profiles[idx]
            arch = p.primary_archetype
            parts.append(f"opp[{idx}]={arch}")
        return " ".join(parts) if parts else "no_opp_data"

    def reset(self) -> None:
        self._profiles.clear()
        self._events.clear()
        self._demo_warnings.clear()


# Module-level singleton (same pattern as teammate_memory)
_opponent_memory = OpponentMemory()


def get_opponent_memory() -> OpponentMemory:
    return _opponent_memory


def reset_opponent_memory() -> None:
    _opponent_memory.reset()


# ── v0.15: Defender formation classification ─────────────────────────

def classify_defender_formation(
    first: dict,
    second: Optional[dict],
    ball_loc: Any,
    own_goal_y: float,
) -> tuple:
    """Classify 2-defender formation and recommend attack approach.

    Returns (formation: str, recommended_attack: str).

    Formations:
      'solo', 'one_up_one_back', 'stacked', 'both_forward', 'both_deep', 'split'

    Recommended attacks:
      'beat_first', 'cutback', 'far_side', 'immediate_shot', 'pass_around', 'default'
    """
    if second is None:
        return "solo", "beat_first"

    same_side = abs(first["x"] - second["x"]) < 800
    first_close = first["dist"] < 1500
    second_deep = second["dist"] > 3000

    if first_close and second_deep:
        # 1st close, 2nd deep → beat first, retain possession
        return "one_up_one_back", "beat_first"

    if first["challenge_angle"] < 0.3 and second_deep:
        # 1st shadowing, 2nd at net → cutback / pass
        return "one_up_one_back", "cutback"

    if same_side:
        # Both same side → far-side target bias
        return "stacked", "far_side"

    if not second_deep and second["challenge_angle"] > 0.5:
        # 2nd cheating forward → immediate shot
        return "both_forward", "immediate_shot"

    if first["dist"] > 2500 and second["dist"] > 2500:
        return "both_deep", "immediate_shot"

    return "split", "default"


# ── OpponentContext ──────────────────────────────────────────────────

@dataclass(frozen=True)
class OpponentContext:
    """Opponent-derived features for the decision policy and handoff planner."""
    nearest_opp_dist: float = 9999.0
    nearest_opp_eta: float = 9999.0
    nearest_opp_challenge_angle: float = 0.0
    opp_prejumping: bool = False
    opp_under_ball: bool = False
    both_behind_play: bool = False
    one_shadowing: bool = False
    opp_boost_starved: bool = False
    threat_level: float = 0.0

    # ── v0.14 ────────────────────────────────────────────────────────
    first_defender_dist: float = 9999.0    # closest opp to ball
    second_defender_dist: float = 9999.0   # second closest
    first_defender_eta: float = 9999.0
    second_defender_eta: float = 9999.0
    blocker_side: str = "none"             # "left" | "right" | "center" | "none"
    front_defender_lane: str = "center"    # "left" | "right" | "center"
    challenge_intercept_side: str = "none" # side the nearest opp would intercept from
    opp_positions: List[Vec3] = field(default_factory=list)  # for lane scoring

    # ── v0.15: Archetype / formation ─────────────────────────────────
    first_defender_archetype: str = "unknown"
    second_defender_archetype: str = "unknown"
    defender_formation: str = "unknown"       # "stacked" | "split" | "one_up_one_back" | etc.
    recommended_attack: str = "default"       # "beat_first" | "cutback" | "far_side" | etc.
    demo_warning: bool = False                # True if any opp is demo-chasing us


def _dist2d(a: Any, b: Any) -> float:
    return math.hypot(float(a.x) - float(b.x), float(a.y) - float(b.y))


def _estimate_eta(dist: float, speed: float, boost: float) -> float:
    if dist < 1.0:
        return 0.0
    eff = max(speed, 500.0)
    if boost > 20.0:
        eff *= 1.25
    return dist / eff


def infer_opponent_context(
    packet: Any,
    player_index: int,
    game_team: Optional[int] = None,
    shadow_distance: float = 2500.0,
    prejump_height: float = 250.0,
    profiling_enabled: bool = True,
    profiling_alpha: float = 0.05,
) -> OpponentContext:
    cars = getattr(packet, "game_cars", None)
    if not cars or player_index < 0 or player_index >= len(cars):
        return OpponentContext()

    my_car = cars[player_index]
    my_team = game_team if game_team is not None else getattr(my_car, "team", None)
    my_loc = my_car.physics.location

    ball_loc = packet.game_ball.physics.location

    # Goal centers
    if my_team == 0:
        own_goal_y = -5120.0
    elif my_team == 1:
        own_goal_y = 5120.0
    else:
        own_goal_y = 0.0

    # ── Collect opponents ──────────────────────────────────────────────
    opponents: List[dict] = []
    opp_positions_out: List[Vec3] = []

    for i, car in enumerate(cars):
        if i == player_index or getattr(car, "team", None) == my_team:
            continue
        loc = car.physics.location
        vel = car.physics.velocity
        opp_dist = _dist2d(loc, ball_loc)
        opp_speed = math.hypot(float(vel.x), float(vel.y))
        opp_boost = float(getattr(car, "boost", 0.0))
        opp_airborne = not bool(getattr(car, "has_wheel_contact", True))
        opp_z = float(loc.z)
        opp_x = float(loc.x)
        opp_y = float(loc.y)

        opp_positions_out.append(Vec3(opp_x, opp_y, opp_z))

        to_ball_x = float(ball_loc.x) - opp_x
        to_ball_y = float(ball_loc.y) - opp_y
        to_ball_h = math.hypot(to_ball_x, to_ball_y)
        if to_ball_h > 1.0 and opp_speed > 1.0:
            challenge_angle = (float(vel.x) * to_ball_x + float(vel.y) * to_ball_y) / (opp_speed * to_ball_h)
        else:
            challenge_angle = 0.0

        ball_to_goal = own_goal_y - float(ball_loc.y)
        opp_to_goal = own_goal_y - opp_y
        behind_play = abs(opp_to_goal) > abs(ball_to_goal) * 1.1 if abs(ball_to_goal) > 100.0 else False

        # Defender lane: where is this opponent relative to goal center x=0?
        if opp_x > 400:
            lane = "right"
        elif opp_x < -400:
            lane = "left"
        else:
            lane = "center"

        opp_data = {
            "index": i, "dist": opp_dist, "speed": opp_speed, "boost": opp_boost,
            "airborne": opp_airborne, "z": opp_z, "x": opp_x, "y": opp_y,
            "challenge_angle": challenge_angle, "behind_play": behind_play,
            "eta": _estimate_eta(opp_dist, opp_speed, opp_boost), "lane": lane,
        }
        opponents.append(opp_data)

        # v0.15: Update opponent archetype profiling
        if profiling_enabled:
            _opponent_memory._alpha = profiling_alpha
            _opponent_memory.update(i, 0.0, opp_data, ball_loc, my_loc)

    if not opponents:
        return OpponentContext(both_behind_play=True, opp_positions=opp_positions_out)

    # ── Sort by distance (first / second defender) ─────────────────────
    by_dist = sorted(opponents, key=lambda o: o["dist"])
    first = by_dist[0]
    second = by_dist[1] if len(by_dist) > 1 else None

    nearest_opp_dist = first["dist"]
    nearest_opp_eta = first["eta"]
    nearest_opp_angle = first["challenge_angle"]
    opp_boost_starved = first["boost"] < 15.0

    first_def_dist = first["dist"]
    first_def_eta = first["eta"]
    second_def_dist = second["dist"] if second else 9999.0
    second_def_eta = second["eta"] if second else 9999.0

    # ── Blocker side (relative to opponent goal center) ─────────────────
    ball_x = float(ball_loc.x)
    if first["x"] > ball_x + 300:
        blocker_side = "right"
    elif first["x"] < ball_x - 300:
        blocker_side = "left"
    elif first["dist"] < 1500:
        blocker_side = "center"
    else:
        blocker_side = "none"

    front_defender_lane = first["lane"]

    # ── Challenge intercept side ───────────────────────────────────────
    if first["x"] > ball_x + 200:
        intercept_side = "right"
    elif first["x"] < ball_x - 200:
        intercept_side = "left"
    else:
        intercept_side = "center"

    # ── Prejump / under ball ───────────────────────────────────────────
    opp_prejumping = first["airborne"] and first["z"] > prejump_height and first["dist"] < 1500.0
    opp_under_ball = first["dist"] < 800.0 and first["z"] < float(ball_loc.z) - 100.0 and float(ball_loc.z) > 300.0

    both_behind = all(o["behind_play"] for o in opponents) if len(opponents) >= 2 else False
    shadowing = [o for o in opponents if o["dist"] > shadow_distance * 0.5 and not o["behind_play"]]
    one_shadowing = len(shadowing) >= 1 and len(opponents) >= 2

    # ── Threat level ───────────────────────────────────────────────────
    threat = 0.0
    if nearest_opp_eta < 0.5:
        threat += 0.5
    elif nearest_opp_eta < 1.0:
        threat += 0.3
    elif nearest_opp_eta < 1.5:
        threat += 0.15
    if nearest_opp_angle > 0.6:
        threat += 0.25
    if opp_prejumping:
        threat += 0.3
    if not opp_boost_starved and nearest_opp_dist < 1000.0:
        threat += 0.15
    if both_behind:
        threat -= 0.3

    # v0.15: Archetype-aware threat adjustment
    first_profile = _opponent_memory.get_profile(first["index"])
    if first_profile.prejumper_score > 0.4 and float(ball_loc.z) > 400:
        threat += 0.15  # prejumper + high ball = extra danger
    if first_profile.insta_challenger_score > 0.5:
        threat += 0.10  # aggressive opponent = more pressure

    # v0.15: Aerial tendency threat boost (from SSLSENv15 OpponentProfiler)
    ball_z = float(ball_loc.z)
    aerial_tendency = first_profile.aerial_tendency_at(ball_z)
    if aerial_tendency > 0.4:
        threat += 0.15  # opponent frequently aerials at this height

    threat = max(0.0, min(1.0, threat))

    # ── v0.15: Defender formation classification ─────────────────────
    formation, recommended_attack = classify_defender_formation(
        first, second, ball_loc, own_goal_y,
    )

    # ── v0.15: Archetype names ───────────────────────────────────────
    first_archetype = first_profile.primary_archetype
    second_archetype = "unknown"
    if second is not None:
        second_profile = _opponent_memory.get_profile(second["index"])
        second_archetype = second_profile.primary_archetype

    # ── v0.15: Demo warning ──────────────────────────────────────────
    demo_warning = any(_opponent_memory.demo_warning(o["index"]) for o in opponents)

    return OpponentContext(
        nearest_opp_dist=nearest_opp_dist,
        nearest_opp_eta=nearest_opp_eta,
        nearest_opp_challenge_angle=nearest_opp_angle,
        opp_prejumping=opp_prejumping,
        opp_under_ball=opp_under_ball,
        both_behind_play=both_behind,
        one_shadowing=one_shadowing,
        opp_boost_starved=opp_boost_starved,
        threat_level=threat,
        first_defender_dist=first_def_dist,
        second_defender_dist=second_def_dist,
        first_defender_eta=first_def_eta,
        second_defender_eta=second_def_eta,
        blocker_side=blocker_side,
        front_defender_lane=front_defender_lane,
        challenge_intercept_side=intercept_side,
        opp_positions=opp_positions_out,
        first_defender_archetype=first_archetype,
        second_defender_archetype=second_archetype,
        defender_formation=formation,
        recommended_attack=recommended_attack,
        demo_warning=demo_warning,
    )
