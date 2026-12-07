"""Command line interface.

Examples:
  python -m offboarding_agent bob@example.com --reason resigned --last-day 5
  python -m offboarding_agent bob@example.com --execute --approve laptop:wipe
  python -m offboarding_agent carol@example.com --reason contract_end --show-retry
  python -m offboarding_agent bob@example.com --model gemini     (needs GEMINI_API_KEY)
  python -m offboarding_agent bob@example.com --model openai     (needs OPENAI_API_KEY)
"""

import argparse
import json
import os
import sys

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

from pydantic import ValidationError  # noqa: E402  (after the environment setting above)
from pydantic_ai.exceptions import UnexpectedModelBehavior  # noqa: E402
from pydantic_ai.messages import ModelRequest, RetryPromptPart, ToolReturnPart  # noqa: E402

from offboarding_agent.agent import PlannerDeps, build_prompt, planner  # noqa: E402
from offboarding_agent.demo_model import demo_model  # noqa: E402
from offboarding_agent.directory import sample_directory  # noqa: E402
from offboarding_agent.executor import execute  # noqa: E402
from offboarding_agent.models import OffboardingRequest  # noqa: E402
from offboarding_agent.policy import review  # noqa: E402

# Shortcuts for the two supported providers: name -> (default model, accepted API key variables).
PROVIDERS = {
    "gemini": ("google:gemini-3.5-flash-lite", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    "openai": ("openai:gpt-4o-mini", ("OPENAI_API_KEY",)),
}
PREFIXES = {"gemini": "gemini", "google": "gemini", "openai": "openai"}


class ModelConfigError(ValueError):
    """The chosen model cannot be used (unknown provider or missing API key)."""


def resolve_model(name: str) -> str:
    """Turn 'gemini', 'openai', 'gemini:<model>' or 'openai:<model>' into a Pydantic AI model name.

    Checks that the provider's API key is set, so the user gets a clear message instead of a stack trace.
    """
    provider, _, model = name.partition(":")
    provider = PREFIXES.get(provider.strip().lower())
    if provider is None:
        raise ModelConfigError(f"unknown model '{name}'. Use demo, gemini, openai, gemini:<model> or openai:<model>")
    default, key_vars = PROVIDERS[provider]
    if not any(os.environ.get(var) for var in key_vars):
        raise ModelConfigError(f"{provider} needs an API key: export {key_vars[0]}=\"your-key\"")
    if not model.strip():
        return default
    return f"{default.split(':')[0]}:{model.strip()}"


STATUS_ICON = {"done": "✅", "dry_run": "🔎", "awaiting_approval": "⏸ ", "skipped": "➖", "failed": "❌"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Plan and run IT offboarding with an AI agent.")
    parser.add_argument("email", help="company email of the person leaving")
    parser.add_argument("--reason", default="resigned", choices=["resigned", "terminated", "contract_end"])
    parser.add_argument("--last-day", type=int, default=0, help="days until the last day (0 = today)")
    parser.add_argument("--notes", default="", help="extra context for the planner")
    parser.add_argument(
        "--model",
        default=os.environ.get("OFFBOARDING_MODEL", "demo"),
        help="demo (offline, default), gemini, openai, or a specific model such as gemini:gemini-3.5-flash "
        "or openai:gpt-4o. Can also be set with OFFBOARDING_MODEL",
    )
    parser.add_argument(
        "--show-retry", action="store_true", help="demo model only: make a mistake first to show the validator at work"
    )
    parser.add_argument("--execute", action="store_true", help="actually run the safe steps (default: dry run)")
    parser.add_argument(
        "--approve",
        action="append",
        default=[],
        metavar="SYSTEM:ACTION",
        help="approve a risky step, e.g. --approve laptop:wipe (repeatable)",
    )
    parser.add_argument("--json", action="store_true", help="print the plan and results as JSON")
    return parser.parse_args(argv)


def validator_feedback(messages) -> list[str]:
    """Messages the output validator sent back to the model, in order."""
    feedback = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if isinstance(part, RetryPromptPart) or (isinstance(part, ToolReturnPart) and part.outcome == "retried"):
                feedback.append(str(part.content))
    return feedback


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        request = OffboardingRequest(
            employee_email=args.email, reason=args.reason, last_day_in_days=args.last_day, notes=args.notes
        )
    except ValidationError as e:
        print(f"Invalid request:\n{e}", file=sys.stderr)
        return 2

    directory_data = sample_directory()  # swap for DirectoryClient(base_url, token) against a real service
    directory = directory_data.client()
    try:
        model = demo_model(make_mistake=args.show_retry) if args.model == "demo" else resolve_model(args.model)
    except ModelConfigError as e:
        print(f"Cannot use that model: {e}", file=sys.stderr)
        return 2

    try:
        result = planner.run_sync(build_prompt(request), deps=PlannerDeps(directory, request), model=model)
    except UnexpectedModelBehavior as e:
        print(f"The planner could not produce a valid plan: {e}", file=sys.stderr)
        return 1

    plan = result.output
    steps = review(plan)
    outcomes = execute(request.employee_email, steps, directory, approved=set(args.approve), dry_run=not args.execute)
    directory.close()

    if args.json:
        print(json.dumps({"plan": plan.model_dump(), "results": [o.model_dump() for o in outcomes]}, indent=2))
        return 0

    model_calls = sum(1 for m in result.all_messages() if m.kind == "response")
    print(f"\nOffboarding plan for {plan.employee_email}  (model calls: {model_calls})")
    for text in validator_feedback(result.all_messages()):
        print("\nThe validator rejected a plan and sent back:\n" + text)
    print()
    print(plan.summary, "\n")
    for step, outcome in zip(steps, outcomes, strict=True):
        target = f" -> {step.transfer_to}" if step.transfer_to else ""
        print(f"{STATUS_ICON[outcome.status]} {step.system:<13} {step.action:<9}{target:<22} {outcome.detail}")

    waiting = [s.key for s, o in zip(steps, outcomes, strict=True) if o.status == "awaiting_approval"]
    if waiting:
        print("\nWaiting for approval. To run them: " + " ".join(f"--approve {k}" for k in waiting))
    if not args.execute:
        print("Dry run: nothing was changed. Add --execute to run the steps.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
