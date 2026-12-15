"""Thompson-sampling ad allocation: the math shared by the server, the worker and the simulator.

Nothing in this package does I/O or reads the clock. Callers pass in time, randomness and state,
so the same functions run behind the Django API and inside the offline simulator.
"""

from adbandit.posterior import ArmState, BetaPrior, BestArmSummary, best_arm_summary
from adbandit.policies import LEARNING_SHOWINGS, POLICIES, Policy, make_policy
from adbandit.guardrails import DismissGuardrail, StopCheck, StoppingRule
from adbandit.attribution import AttributionBook, ClickOutcome, Impression
from adbandit.scenarios import DriftEvent, Scenario, load_scenario

__all__ = [
    "ArmState",
    "AttributionBook",
    "BestArmSummary",
    "BetaPrior",
    "ClickOutcome",
    "DismissGuardrail",
    "DriftEvent",
    "Impression",
    "LEARNING_SHOWINGS",
    "POLICIES",
    "Policy",
    "Scenario",
    "StopCheck",
    "StoppingRule",
    "best_arm_summary",
    "load_scenario",
    "make_policy",
]
