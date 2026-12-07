"""Client for the company directory API, plus a fake in-memory directory for demos and tests.

The client speaks plain REST over httpx, in the style of Microsoft Graph
(JSON responses, lists wrapped in "value", bearer token auth). Pointing it at a
real service means changing the base URL and token, not the agent.
"""

import json
import os
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel

from offboarding_agent.config import DIRECTORY_BASE_URL


class Employee(BaseModel):
    email: str
    display_name: str
    department: str
    job_title: str
    employment_type: str  # "employee" or "contractor"
    manager_email: str | None
    account_enabled: bool


class Account(BaseModel):
    system: str
    status: str  # "active", "disabled", "deleted", "wiped", "transferred"
    detail: str = ""


class DirectoryError(Exception):
    """The directory refused an action or could not be reached."""


class DirectoryClient:
    """Typed wrapper around the directory REST API."""

    def __init__(
        self, base_url: str = DIRECTORY_BASE_URL, token: str | None = None, transport: httpx.BaseTransport | None = None
    ) -> None:
        token = token or os.environ.get("DIRECTORY_TOKEN")
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(base_url=base_url, headers=headers, timeout=10, transport=transport)

    def close(self) -> None:
        self._http.close()

    def get_employee(self, email: str) -> Employee | None:
        response = self._http.get(f"/users/{email}")
        if response.status_code == 404:
            return None
        self._raise_for_status(response)
        return Employee.model_validate(response.json())

    def list_accounts(self, email: str) -> list[Account]:
        response = self._http.get(f"/users/{email}/accounts")
        self._raise_for_status(response)
        return [Account.model_validate(item) for item in response.json()["value"]]

    def apply_action(self, email: str, system: str, action: str, transfer_to: str | None = None) -> Account:
        body = {"action": action}
        if transfer_to is not None:
            body["transfer_to"] = transfer_to
        response = self._http.post(f"/users/{email}/accounts/{system}/actions", json=body)
        self._raise_for_status(response)
        return Account.model_validate(response.json())

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.is_success:
            return
        try:
            message = response.json().get("error", response.text)
        except ValueError:
            message = response.text
        raise DirectoryError(f"directory returned {response.status_code}: {message}")


# ---------------------------------------------------------------------------
# Fake directory: an in-memory server for demos and tests (plugged in with MockTransport)
# ---------------------------------------------------------------------------
RESULT_STATUS = {"disable": "disabled", "delete": "deleted", "wipe": "wiped", "transfer": "transferred"}


@dataclass
class FakeDirectory:
    employees: dict[str, dict] = field(default_factory=dict)
    accounts: dict[str, dict[str, dict]] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)  # every action received, for tests

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")  # e.g. ["v1", "users", "bob@...", "accounts"]
        if parts and parts[0] == "v1":
            parts = parts[1:]

        if request.method == "GET" and len(parts) == 2 and parts[0] == "users":
            employee = self.employees.get(parts[1])
            return httpx.Response(200, json=employee) if employee else httpx.Response(404, json={"error": "not found"})

        if request.method == "GET" and len(parts) == 3 and parts[2] == "accounts":
            accounts = self.accounts.get(parts[1], {})
            return httpx.Response(200, json={"value": list(accounts.values())})

        if request.method == "POST" and len(parts) == 5 and parts[2] == "accounts" and parts[4] == "actions":
            return self._apply(parts[1], parts[3], json.loads(request.content))

        return httpx.Response(404, json={"error": f"no route for {request.method} {request.url.path}"})

    def _apply(self, email: str, system: str, body: dict) -> httpx.Response:
        account = self.accounts.get(email, {}).get(system)
        if account is None:
            return httpx.Response(404, json={"error": f"{email} has no {system} account"})
        action = body.get("action")
        self.calls.append(f"{email}:{system}:{action}")
        if action == "retain":
            return httpx.Response(200, json=account)
        if action == "transfer":
            target = body.get("transfer_to")
            if target not in self.employees or not self.employees[target]["account_enabled"]:
                return httpx.Response(400, json={"error": f"cannot transfer to {target}: not an active user"})
            account = {**account, "status": "transferred", "detail": f"to {target}"}
        elif action in RESULT_STATUS:
            account = {**account, "status": RESULT_STATUS[action]}
        else:
            return httpx.Response(400, json={"error": f"unknown action {action}"})
        self.accounts[email][system] = account
        if system == "entra_id" and action in ("disable", "delete"):
            self.employees[email]["account_enabled"] = False
        return httpx.Response(200, json=account)

    def client(self) -> DirectoryClient:
        return DirectoryClient(transport=httpx.MockTransport(self.handle))


def sample_directory() -> FakeDirectory:
    """A small company for demos and tests."""

    def person(email, name, dept, title, kind, manager):
        return {
            "email": email,
            "display_name": name,
            "department": dept,
            "job_title": title,
            "employment_type": kind,
            "manager_email": manager,
            "account_enabled": True,
        }

    def accounts(*systems):
        return {s: {"system": s, "status": "active", "detail": ""} for s in systems}

    directory = FakeDirectory()
    directory.employees = {
        "maya@example.com": person(
            "maya@example.com", "Maya Iyer", "Engineering", "Engineering Manager", "employee", None
        ),
        "bob@example.com": person(
            "bob@example.com", "Bob Kumar", "Engineering", "Software Engineer", "employee", "maya@example.com"
        ),
        "carol@example.com": person(
            "carol@example.com", "Carol Diaz", "Engineering", "Contract Developer", "contractor", "maya@example.com"
        ),
        "dan@example.com": person(
            "dan@example.com", "Dan Rao", "IT", "Systems Administrator", "employee", "maya@example.com"
        ),
    }
    directory.accounts = {
        "maya@example.com": accounts("entra_id", "teams", "outlook"),
        "bob@example.com": accounts("entra_id", "teams", "outlook", "sharepoint", "vpn", "github", "laptop"),
        "carol@example.com": accounts("entra_id", "teams", "github", "laptop"),
        "dan@example.com": accounts("entra_id", "teams", "outlook", "vpn", "admin_portal", "laptop"),
    }
    return directory
