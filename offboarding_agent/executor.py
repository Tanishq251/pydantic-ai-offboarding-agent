"""Runs reviewed steps against the directory. Dry run by default; risky steps wait for approval."""

from offboarding_agent.directory import DirectoryClient, DirectoryError
from offboarding_agent.models import ReviewedStep, StepResult


def execute(
    employee_email: str,
    steps: list[ReviewedStep],
    directory: DirectoryClient,
    approved: set[str] | None = None,
    dry_run: bool = True,
) -> list[StepResult]:
    """Run each step and report what happened.

    `approved` holds step keys like "laptop:wipe" that a person has approved.
    A failed step does not stop the others: every account still gets attempted,
    and the report shows exactly what is left to fix.
    """
    approved = approved or set()
    results: list[StepResult] = []

    for step in steps:
        if step.action == "retain":
            results.append(
                StepResult(system=step.system, action=step.action, status="skipped", detail="kept on purpose")
            )
            continue
        if step.requires_approval and step.key not in approved:
            results.append(
                StepResult(
                    system=step.system,
                    action=step.action,
                    status="awaiting_approval",
                    detail=step.approval_reason or "needs approval",
                )
            )
            continue
        if dry_run:
            results.append(
                StepResult(system=step.system, action=step.action, status="dry_run", detail="would run (dry run)")
            )
            continue
        try:
            account = directory.apply_action(employee_email, step.system, step.action, step.transfer_to)
            results.append(
                StepResult(system=step.system, action=step.action, status="done", detail=f"now {account.status}")
            )
        except DirectoryError as e:
            results.append(StepResult(system=step.system, action=step.action, status="failed", detail=str(e)))

    return results
