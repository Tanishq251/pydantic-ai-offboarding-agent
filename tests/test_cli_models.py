"""Choosing between Gemini and OpenAI from the command line (no real model calls)."""

import pytest

from offboarding_agent.cli import ModelConfigError, main, resolve_model

KEYS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY")


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize(
    ("name", "key", "expected"),
    [
        ("gemini", "GEMINI_API_KEY", "google:gemini-3.5-flash-lite"),
        ("gemini", "GOOGLE_API_KEY", "google:gemini-3.5-flash-lite"),
        ("GEMINI", "GEMINI_API_KEY", "google:gemini-3.5-flash-lite"),
        ("gemini:gemini-3.5-flash", "GEMINI_API_KEY", "google:gemini-3.5-flash"),
        ("google:gemini-3.5-pro", "GOOGLE_API_KEY", "google:gemini-3.5-pro"),
        ("openai", "OPENAI_API_KEY", "openai:gpt-4o-mini"),
        ("openai:gpt-4o", "OPENAI_API_KEY", "openai:gpt-4o"),
    ],
)
def test_shortcuts_resolve_to_model_names(monkeypatch, name, key, expected):
    monkeypatch.setenv(key, "test-key")
    assert resolve_model(name) == expected


@pytest.mark.parametrize(("name", "needed"), [("gemini", "GEMINI_API_KEY"), ("openai", "OPENAI_API_KEY")])
def test_missing_key_gives_a_clear_error(name, needed):
    with pytest.raises(ModelConfigError, match=needed):
        resolve_model(name)


def test_gemini_key_does_not_unlock_openai(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    with pytest.raises(ModelConfigError, match="OPENAI_API_KEY"):
        resolve_model("openai")


@pytest.mark.parametrize("name", ["anthropic", "mistral:large", "", "llama3"])
def test_unknown_providers_are_rejected(name):
    with pytest.raises(ModelConfigError, match="unknown model"):
        resolve_model(name)


def test_cli_exits_cleanly_without_a_key(capsys):
    assert main(["bob@example.com", "--model", "gemini"]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().err


def test_demo_model_needs_no_key(capsys):
    assert main(["bob@example.com"]) == 0
    assert "Offboarding plan" in capsys.readouterr().out
