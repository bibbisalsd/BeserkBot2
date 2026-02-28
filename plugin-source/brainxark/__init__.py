try:
    from .comms import TeamComms
    from .field_predictor import CarArrival, FieldPrediction, FieldPredictor
    from .geometry import BallPrediction, ShotTarget, TargetScore, Vec3
    from .handoff_planner import HandoffIntent, HandoffPacket, HandoffPlan
    from .opponent_awareness import OpponentContext, OpponentMemory, OpponentProfile
    from .possession import PossessionState, PossessionTracker
    from .role_model import Role, RoleState
    from .switch_latency import SwitchLatencyTracker
    from .teammate_intent import TeammateIntent
except Exception:
    from comms import TeamComms
    from field_predictor import CarArrival, FieldPrediction, FieldPredictor
    from geometry import BallPrediction, ShotTarget, TargetScore, Vec3
    from handoff_planner import HandoffIntent, HandoffPacket, HandoffPlan
    from opponent_awareness import OpponentContext, OpponentMemory, OpponentProfile
    from possession import PossessionState, PossessionTracker
    from role_model import Role, RoleState
    from switch_latency import SwitchLatencyTracker
    from teammate_intent import TeammateIntent

__all__ = [
    "TeammateIntent", "OpponentContext", "OpponentProfile", "OpponentMemory",
    "RoleState", "Role",
    "Vec3", "BallPrediction", "TargetScore", "ShotTarget",
    "HandoffPlan", "HandoffIntent", "HandoffPacket",
    "SwitchLatencyTracker",
    "PossessionTracker", "PossessionState",
    "FieldPredictor", "FieldPrediction", "CarArrival",
    "TeamComms",
]
