"""Tests for the agent: hard rules, the retry loop, and full runs with scripted models (no real LLM)."""

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from offboarding_agent.agent import build_prompt, plan_problems, planner
from offboarding_agent.cli import main
from offboarding_agent.demo_model import demo_model
from offboarding_agent.directory import DirectoryError
from offboarding_agent.models import OffboardingPlan


def plan_for(email, *steps):
    return OffboardingPlan.model_validate(
        {"employee_email": email, "summary": "test plan", "steps": [{"reason": "test step", **s} for s in steps]}
    )


BOB_GOOD = [
    {"system": "entra_id", "action": "disable"},
    {"system": "teams", "action": "disable"},
    {"system": "outlook", "action": "transfer", "transfer_to": "maya@example.com"},
    {"system": "sharepoint", "action": "transfer", "transfer_to": "maya@example.com"},
    {"system": "vpn", "action": "disable"},
    {"system": "github", "action": "disable"},
    {"system": "laptop", "action": "wipe"},
]


# ---------------- hard rules ----------------


def test_good_plan_has_no_problems(make_deps):
    assert plan_problems(plan_for("bob@example.com", *BOB_GOOD), make_deps()) == []


def test_missing_identity_and_forgotten_account(make_deps):
    steps = [s for s in BOB_GOOD if s["system"] not in ("entra_id", "vpn")]
    problems = " ".join(plan_problems(plan_for("bob@example.com", *steps), make_deps()))
    assert "must include entra_id: disable" in problems
    assert "vpn" in problems


def test_duplicate_and_unknown_systems(make_deps):
    steps = [*BOB_GOOD, {"system": "teams", "action": "delete"}, {"system": "admin_portal", "action": "disable"}]
    problems = " ".join(plan_problems(plan_for("bob@example.com", *steps), make_deps()))
    assert "repeated: teams" in problems
    assert "no account on: admin_portal" in problems


def test_transfer_targets_are_checked(make_deps):
    steps = [s for s in BOB_GOOD if s["system"] not in ("outlook", "sharepoint")]
    steps += [
        {"system": "outlook", "action": "transfer", "transfer_to": "bob@example.com"},
        {"system": "sharepoint", "action": "transfer", "transfer_to": "ghost@example.com"},
    ]
    problems = " ".join(plan_problems(plan_for("bob@example.com", *steps), make_deps()))
    assert "person who is leaving" in problems
    assert "ghost@example.com is not an active employee" in problems


def test_contractor_data_is_never_transferred(make_deps):
    steps = [
        {"system": "entra_id", "action": "disable"},
        {"system": "teams", "action": "disable"},
        {"system": "github", "action": "disable"},
        {"system": "laptop", "action": "wipe"},
    ]
    deps = make_deps(email="carol@example.com", reason="contract_end", last_day=0)
    assert plan_problems(plan_for("carol@example.com", *steps), deps) == []
    steps[1] = {"system": "teams", "action": "transfer", "transfer_to": "maya@example.com"}
    assert "contractors" in " ".join(plan_problems(plan_for("carol@example.com", *steps), deps))


# ---------------- full agent runs (scripted models) ----------------


def test_demo_model_produces_a_valid_plan(make_deps):
    deps = make_deps()
    result = planner.run_sync(build_prompt(deps.request), deps=deps, model=demo_model())
    assert {(s.system, s.action) for s in result.output.steps} == {(s["system"], s["action"]) for s in BOB_GOOD}


def test_validator_makes_the_model_fix_its_plan(make_deps):
    deps = make_deps()
    result = planner.run_sync(build_prompt(deps.request), deps=deps, model=demo_model(make_mistake=True))
    responses = [m for m in result.all_messages() if m.kind == "response"]
    assert len(responses) == 3  # tools, broken plan, corrected plan
    assert any(s.system == "entra_id" for s in result.output.steps)


def test_legal_hold_keeps_the_laptop(make_deps):
    deps = make_deps(notes="Legal hold: keep the laptop")
    result = planner.run_sync(build_prompt(deps.request), deps=deps, model=demo_model())
    laptop = next(s for s in result.output.steps if s.system == "laptop")
    assert laptop.action == "retain"


def test_a_model_that_never_complies_is_stopped(make_deps):
    def stubborn(messages, info):
        bad = {
            "employee_email": "bob@example.com",
            "summary": "x",
            "steps": [{"system": "teams", "action": "disable", "reason": "only teams"}],
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, bad)])

    deps = make_deps()
    with pytest.raises(UnexpectedModelBehavior):
        planner.run_sync(build_prompt(deps.request), deps=deps, model=FunctionModel(stubborn))


def test_unknown_employee_is_reported(make_deps, directory):
    deps = make_deps()
    assert deps.directory.get_employee("nobody@example.com") is None
    with pytest.raises(DirectoryError):
        deps.directory.apply_action("bob@example.com", "admin_portal", "disable")


# ---------------- command line ----------------


def test_cli_dry_run(capsys):
    assert main(["bob@example.com", "--last-day", "5"]) == 0
    out = capsys.readouterr().out
    assert "Dry run: nothing was changed" in out
    assert "--approve laptop:wipe" in out


def test_cli_rejects_invalid_request(capsys):
    assert main(["bob@gmail.com"]) == 2
    assert "Invalid request" in capsys.readouterr().err
