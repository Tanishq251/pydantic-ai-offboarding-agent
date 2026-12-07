import os

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import pydantic_ai.models  # noqa: E402
import pytest  # noqa: E402

from offboarding_agent.agent import PlannerDeps  # noqa: E402
from offboarding_agent.directory import sample_directory  # noqa: E402
from offboarding_agent.models import OffboardingRequest  # noqa: E402

# Safety net: any test that accidentally tries to call a real LLM fails instead of spending money.
pydantic_ai.models.ALLOW_MODEL_REQUESTS = False


@pytest.fixture
def directory():
    """A fresh fake company for every test."""
    return sample_directory()


@pytest.fixture
def make_deps(directory):
    def _make(email="bob@example.com", reason="resigned", last_day=5, notes=""):
        request = OffboardingRequest(employee_email=email, reason=reason, last_day_in_days=last_day, notes=notes)
        return PlannerDeps(directory=directory.client(), request=request)

    return _make
