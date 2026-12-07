"""The planning agent.

The language model READS the directory through tools and PROPOSES a plan.
It never changes anything itself: there is no tool that disables or deletes.
Every proposed plan is checked by `validate_plan`; if a hard rule is broken,
the model gets the reason back (ModelRetry) and must produce a corrected plan.
"""

from dataclasses import dataclass

from pydantic_ai import Agent, ModelRetry, RunContext

from offboarding_agent.config import IDENTITY_SYSTEM
from offboarding_agent.directory import DirectoryClient
from offboarding_agent.models import OffboardingPlan, OffboardingRequest

INSTRUCTIONS = f"""
You plan IT offboarding for an employee who is leaving the company.

1. Call get_employee and list_accounts for the person leaving.
2. Propose exactly one step for every account they have that is still active.
3. Always include {IDENTITY_SYSTEM}: disable.
4. Mailbox (outlook) and files (sharepoint): transfer to the person's manager, unless they are a contractor.
5. Contractors: never transfer data; disable or delete instead.
6. Laptops: wipe, unless the notes ask to keep the device (then retain).
7. Other accounts: disable.
8. Give every step a short reason. Write a two or three sentence summary for HR.
You only plan. You cannot make changes; a person reviews risky steps before anything runs.
""".strip()


@dataclass
class PlannerDeps:
    directory: DirectoryClient
    request: OffboardingRequest


planner = Agent(
    deps_type=PlannerDeps,
    output_type=OffboardingPlan,
    instructions=INSTRUCTIONS,
    retries=3,
    name="offboarding_planner",
)


# ---------------------------------------------------------------------------
# Tools: read only
# ---------------------------------------------------------------------------
@planner.tool
def get_employee(ctx: RunContext[PlannerDeps], email: str) -> dict:
    """Look up a person in the company directory: name, department, job title,
    employment type (employee or contractor), manager email and whether the account is enabled."""
    employee = ctx.deps.directory.get_employee(email.strip().lower())
    if employee is None:
        raise ModelRetry(f"no person with email {email} exists in the directory")
    return employee.model_dump()


@planner.tool
def list_accounts(ctx: RunContext[PlannerDeps], email: str) -> list[dict]:
    """List every system account a person has, with its current status (active, disabled, ...)."""
    return [account.model_dump() for account in ctx.deps.directory.list_accounts(email.strip().lower())]


# ---------------------------------------------------------------------------
# Hard rules: code decides, the model must comply
# ---------------------------------------------------------------------------
def plan_problems(plan: OffboardingPlan, deps: PlannerDeps) -> list[str]:
    """Return every rule the plan breaks (an empty list means the plan is acceptable)."""
    request = deps.request
    problems: list[str] = []

    if plan.employee_email != request.employee_email:
        problems.append(f"the plan must be for {request.employee_email}, not {plan.employee_email}")

    systems = [step.system for step in plan.steps]
    duplicates = sorted({s for s in systems if systems.count(s) > 1})
    if duplicates:
        problems.append(f"each system may appear only once; repeated: {', '.join(duplicates)}")

    identity = next((s for s in plan.steps if s.system == IDENTITY_SYSTEM), None)
    if identity is None or identity.action != "disable":
        problems.append(f"the plan must include {IDENTITY_SYSTEM}: disable")

    accounts = {a.system: a for a in deps.directory.list_accounts(request.employee_email)}
    unknown = [s for s in systems if s not in accounts]
    if unknown:
        problems.append(f"the employee has no account on: {', '.join(unknown)}")
    missing = [name for name, a in accounts.items() if a.status == "active" and name not in systems]
    if missing:
        problems.append(f"these active accounts have no step: {', '.join(missing)}")

    employee = deps.directory.get_employee(request.employee_email)
    is_contractor = employee is not None and employee.employment_type == "contractor"
    for step in plan.steps:
        if step.transfer_to is None:
            continue
        if is_contractor:
            problems.append(f"{step.system}: contractors' data must not be transferred")
        if step.transfer_to == request.employee_email:
            problems.append(f"{step.system}: cannot transfer data to the person who is leaving")
            continue
        target = deps.directory.get_employee(step.transfer_to)
        if target is None or not target.account_enabled:
            problems.append(f"{step.system}: transfer_to {step.transfer_to} is not an active employee")

    return problems


@planner.output_validator
def validate_plan(ctx: RunContext[PlannerDeps], plan: OffboardingPlan) -> OffboardingPlan:
    problems = plan_problems(plan, ctx.deps)
    if problems:
        raise ModelRetry("Fix these problems and return the full corrected plan:\n- " + "\n- ".join(problems))
    return plan


def build_prompt(request: OffboardingRequest) -> str:
    return (
        f"Plan the offboarding of {request.employee_email}. "
        f"Reason: {request.reason}. Last day in {request.last_day_in_days} day(s). "
        f"Notes from HR: {request.notes or 'none'}."
    )
