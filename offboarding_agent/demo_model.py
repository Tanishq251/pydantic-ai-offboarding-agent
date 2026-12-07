"""A scripted stand in for a real LLM, so the agent runs offline with no API key.

It behaves like a careful model: it calls the read tools, then follows the
written instructions to build a plan. With `make_mistake=True`, its first plan
forgets an account and skips the identity step, to show how the output
validator sends the problems back and forces a corrected plan.

Real models are used by passing a model name instead, for example
"openai:gpt-4o-mini" (see the README).
"""

from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

TRANSFER_TO_MANAGER = {"outlook", "sharepoint"}


def _tool_results(messages: list[ModelMessage]) -> dict[str, object]:
    found: dict[str, object] = {}
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    found[part.tool_name] = part.content
    return found


def _prompt_text(messages: list[ModelMessage]) -> str:
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    return part.content
    return ""


def _email_from_prompt(prompt: str) -> str:
    # The prompt starts: "Plan the offboarding of someone@example.com. ..."
    return prompt.split("offboarding of ", 1)[1].split(" ", 1)[0].rstrip(".")


def _build_plan(employee: dict, accounts: list[dict], prompt: str, broken: bool) -> dict:
    contractor = employee["employment_type"] == "contractor"
    manager = employee["manager_email"]
    keep_laptop = "legal hold" in prompt.lower() or "keep the laptop" in prompt.lower()

    steps = []
    for account in accounts:
        if account["status"] != "active":
            continue
        system = account["system"]
        if system == "laptop":
            action = "retain" if keep_laptop else "wipe"
            steps.append(
                {
                    "system": system,
                    "action": action,
                    "reason": "kept for legal hold" if keep_laptop else "remove company data from the device",
                }
            )
        elif system in TRANSFER_TO_MANAGER and not contractor and manager:
            steps.append(
                {
                    "system": system,
                    "action": "transfer",
                    "transfer_to": manager,
                    "reason": "hand work files to the manager",
                }
            )
        else:
            steps.append({"system": system, "action": "disable", "reason": "remove access, keep data"})

    if broken:  # the deliberate mistake: forget the identity and the last account
        steps = [s for s in steps if s["system"] != "entra_id"][:-1]

    kind = "contractor" if contractor else "employee"
    summary = (
        f"{employee['display_name']} ({kind}, {employee['department']}) is leaving. "
        f"{len(steps)} accounts are covered: sign in is disabled first, "
        f"{'no data is transferred' if contractor else 'work files go to ' + str(manager)}."
    )
    return {"employee_email": employee["email"], "summary": summary, "steps": steps}


def demo_model(make_mistake: bool = False) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompt = _prompt_text(messages)
        email = _email_from_prompt(prompt)
        results = _tool_results(messages)

        if "get_employee" not in results or "list_accounts" not in results:
            return ModelResponse(
                parts=[
                    ToolCallPart("get_employee", {"email": email}),
                    ToolCallPart("list_accounts", {"email": email}),
                ]
            )

        output_tool = info.output_tools[0].name
        already_retried = output_tool in results  # the validator sent problems back
        plan = _build_plan(
            results["get_employee"], results["list_accounts"], prompt, broken=make_mistake and not already_retried
        )
        return ModelResponse(parts=[ToolCallPart(output_tool, plan)])

    return FunctionModel(respond, model_name="demo-planner")
