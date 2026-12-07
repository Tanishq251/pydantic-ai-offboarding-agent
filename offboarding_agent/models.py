"""Pydantic models: HR's request, the agent's plan, and execution results."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from offboarding_agent.config import COMPANY_DOMAIN, LAPTOP_ACTIONS

System = Literal["entra_id", "teams", "outlook", "sharepoint", "vpn", "github", "admin_portal", "laptop"]
Action = Literal["disable", "delete", "transfer", "wipe", "retain"]


def _clean_email(value):
    if isinstance(value, str):
        return value.strip().lower()
    return value


def _check_company_email(value: str, field: str) -> str:
    if not value.endswith(COMPANY_DOMAIN):
        raise ValueError(f"{field} must end with {COMPANY_DOMAIN}, got {value}")
    return value


# ---------------------------------------------------------------------------
# Input from HR
# ---------------------------------------------------------------------------
class OffboardingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employee_email: str = Field(description="Company email of the person leaving.")
    reason: Literal["resigned", "terminated", "contract_end"]
    last_day_in_days: int = Field(ge=0, le=30, description="Days until the last working day; 0 means today.")
    notes: str = Field(default="", max_length=500, description="Anything the planner should know.")

    @field_validator("employee_email", mode="before")
    @classmethod
    def clean_employee_email(cls, value):
        return _clean_email(value)

    @field_validator("employee_email")
    @classmethod
    def check_domain(cls, value: str) -> str:
        return _check_company_email(value, "employee_email")

    @model_validator(mode="after")
    def terminated_means_today(self):
        if self.reason == "terminated" and self.last_day_in_days != 0:
            raise ValueError("for a termination, last_day_in_days must be 0 (access is removed today)")
        return self


# ---------------------------------------------------------------------------
# What the agent produces
# ---------------------------------------------------------------------------
class PlannedStep(BaseModel):
    """One action on one system. The rules below are checked on every step the model proposes."""

    system: System
    action: Action
    transfer_to: str | None = Field(default=None, description="Recipient email, only for 'transfer'.")
    reason: str = Field(min_length=5, max_length=200, description="Short explanation for the audit log.")

    @field_validator("system", "action", mode="before")
    @classmethod
    def clean_choice(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("transfer_to", mode="before")
    @classmethod
    def clean_transfer_to(cls, value):
        return _clean_email(value)

    @field_validator("transfer_to")
    @classmethod
    def check_target_domain(cls, value: str | None) -> str | None:
        if value is not None:
            _check_company_email(value, "transfer_to")
        return value

    @model_validator(mode="after")
    def transfer_target_rules(self):
        if self.action == "transfer" and self.transfer_to is None:
            raise ValueError(f"{self.system}: 'transfer' needs transfer_to")
        if self.action != "transfer" and self.transfer_to is not None:
            raise ValueError(f"{self.system}: transfer_to must be empty for action '{self.action}'")
        return self

    @model_validator(mode="after")
    def laptop_rules(self):
        if self.action == "wipe" and self.system != "laptop":
            raise ValueError(f"'wipe' is only for laptops, not {self.system}")
        if self.system == "laptop" and self.action not in LAPTOP_ACTIONS:
            raise ValueError(f"laptop action must be one of {sorted(LAPTOP_ACTIONS)}, got '{self.action}'")
        return self

    @property
    def key(self) -> str:
        return f"{self.system}:{self.action}"


class OffboardingPlan(BaseModel):
    """The agent's structured output."""

    employee_email: str
    summary: str = Field(description="Two or three sentences for HR explaining the plan.")
    steps: list[PlannedStep] = Field(min_length=1)


# ---------------------------------------------------------------------------
# After the policy review and execution
# ---------------------------------------------------------------------------
class ReviewedStep(PlannedStep):
    requires_approval: bool
    approval_reason: str | None = None


class StepResult(BaseModel):
    system: System
    action: Action
    status: Literal["done", "awaiting_approval", "skipped", "failed", "dry_run"]
    detail: str
