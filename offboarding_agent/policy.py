"""Approval policy, applied by code AFTER the agent has planned.

The model is never asked which steps are risky: that decision is deterministic,
so it cannot be talked out of it and it is easy to test.
"""

from offboarding_agent.config import (
    DATA_MOVING_ACTIONS,
    IDENTITY_SYSTEM,
    IRREVERSIBLE_ACTIONS,
    PRIVILEGED_SYSTEMS,
)
from offboarding_agent.models import OffboardingPlan, PlannedStep, ReviewedStep


def approval_reason(step: PlannedStep) -> str | None:
    """Why a step needs a human, or None if it is safe to run automatically."""
    if step.action in IRREVERSIBLE_ACTIONS:
        return f"'{step.action}' cannot be undone"
    if step.action in DATA_MOVING_ACTIONS:
        return f"moves data to {step.transfer_to}"
    if step.system in PRIVILEGED_SYSTEMS and step.action != "disable":
        return f"{step.system} is a privileged system"
    return None


def review(plan: OffboardingPlan) -> list[ReviewedStep]:
    """Attach approval requirements and put the identity step first.

    Disabling the identity first cuts off sign in everywhere at once, so the
    person cannot react while the remaining steps run.
    """
    reviewed = []
    for step in plan.steps:
        reason = approval_reason(step)
        reviewed.append(ReviewedStep(**step.model_dump(), requires_approval=reason is not None, approval_reason=reason))
    return sorted(reviewed, key=lambda s: s.system != IDENTITY_SYSTEM)
