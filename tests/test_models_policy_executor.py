"""Unit tests for the parts that do not involve a model: validation, approval policy, execution."""

import pytest
from pydantic import ValidationError

from offboarding_agent.executor import execute
from offboarding_agent.models import OffboardingPlan, OffboardingRequest, PlannedStep
from offboarding_agent.policy import review


def step(system, action, transfer_to=None):
    return PlannedStep(system=system, action=action, transfer_to=transfer_to, reason="test step")


# ---------------- models ----------------


def test_request_is_cleaned():
    request = OffboardingRequest(employee_email="  Bob@Example.COM ", reason="resigned", last_day_in_days=3)
    assert request.employee_email == "bob@example.com"


def test_request_rejects_outside_email():
    with pytest.raises(ValidationError, match="must end with @example.com"):
        OffboardingRequest(employee_email="bob@gmail.com", reason="resigned", last_day_in_days=3)


def test_termination_must_be_today():
    with pytest.raises(ValidationError, match="must be 0"):
        OffboardingRequest(employee_email="bob@example.com", reason="terminated", last_day_in_days=7)


@pytest.mark.parametrize(
    ("system", "action", "transfer_to", "message"),
    [
        ("outlook", "transfer", None, "needs transfer_to"),
        ("vpn", "disable", "maya@example.com", "must be empty"),
        ("teams", "wipe", None, "only for laptops"),
        ("laptop", "delete", None, "laptop action must be one of"),
        ("outlook", "transfer", "maya@gmail.com", "must end with @example.com"),
    ],
)
def test_step_rules(system, action, transfer_to, message):
    with pytest.raises(ValidationError, match=message):
        step(system, action, transfer_to)


def test_step_is_cleaned():
    cleaned = step(" Outlook ", "TRANSFER", " Maya@Example.com ")
    assert (cleaned.system, cleaned.action, cleaned.transfer_to) == ("outlook", "transfer", "maya@example.com")


# ---------------- policy ----------------


def test_review_flags_risky_steps_and_puts_identity_first():
    plan = OffboardingPlan(
        employee_email="bob@example.com",
        summary="test",
        steps=[
            step("teams", "disable"),
            step("laptop", "wipe"),
            step("outlook", "transfer", "maya@example.com"),
            step("github", "delete"),
            step("admin_portal", "disable"),
            step("entra_id", "disable"),
        ],
    )
    reviewed = {s.system: s for s in review(plan)}
    assert review(plan)[0].system == "entra_id"
    assert not reviewed["teams"].requires_approval
    assert not reviewed["admin_portal"].requires_approval  # disabling is reversible
    assert reviewed["laptop"].requires_approval and "cannot be undone" in reviewed["laptop"].approval_reason
    assert reviewed["outlook"].requires_approval and "moves data" in reviewed["outlook"].approval_reason
    assert reviewed["github"].requires_approval


# ---------------- executor ----------------


def reviewed(*steps):
    return review(OffboardingPlan(employee_email="bob@example.com", summary="test", steps=list(steps)))


def test_dry_run_changes_nothing(directory):
    results = execute("bob@example.com", reviewed(step("entra_id", "disable")), directory.client())
    assert results[0].status == "dry_run"
    assert directory.calls == []


def test_risky_step_waits_until_approved(directory):
    steps = reviewed(step("entra_id", "disable"), step("laptop", "wipe"))
    client = directory.client()

    first = execute("bob@example.com", steps, client, dry_run=False)
    assert [r.status for r in first] == ["done", "awaiting_approval"]

    second = execute("bob@example.com", steps[1:], client, approved={"laptop:wipe"}, dry_run=False)
    assert second[0].status == "done"
    assert directory.accounts["bob@example.com"]["laptop"]["status"] == "wiped"


def test_failure_does_not_stop_other_steps(directory):
    steps = reviewed(
        step("entra_id", "disable"), step("outlook", "transfer", "ghost@example.com"), step("vpn", "disable")
    )
    results = execute("bob@example.com", steps, directory.client(), approved={"outlook:transfer"}, dry_run=False)
    assert [r.status for r in results] == ["done", "failed", "done"]
    assert "not an active user" in results[1].detail


def test_retain_is_skipped(directory):
    results = execute("bob@example.com", reviewed(step("laptop", "retain")), directory.client(), dry_run=False)
    assert results[0].status == "skipped"
    assert directory.calls == []
