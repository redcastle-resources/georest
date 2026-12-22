import os
import sys

import pytest

pytest.importorskip("google.adk")
pytest.importorskip("keyring")

from georest.chat import agent as chat_agent  # noqa: E402
from georest.chat import config, servers  # noqa: E402
from tests.test_chat_fakes import ScriptedLlm  # noqa: E402


@pytest.fixture
def blank(monkeypatch, tmp_path):
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
                "GOOGLE_GENAI_USE_VERTEXAI", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    # no keychain: the environment only
    monkeypatch.setattr(config, "get_secret", lambda name: (os.environ.get(config.SECRETS[name]), "env")
                        if os.environ.get(config.SECRETS[name]) else (None, None))
    monkeypatch.setenv("GEOREST_DATA_DIR", str(tmp_path))
    return config.Config(tmp_path / "c.toml")


def test_nothing_configured_names_the_env_var(blank):
    with pytest.raises(chat_agent.NotConfigured) as e:
        chat_agent.resolve_model(blank)
    assert "GEMINI_API_KEY" in str(e.value) and "georest login model" in str(e.value)


def test_gemini_from_env(blank, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gem-env-123456")
    assert chat_agent.resolve_model(blank) == "gemini-2.5-flash"


def test_anthropic_override_is_litellm(blank, monkeypatch):
    monkeypatch.setattr(config, "get_secret", lambda name: ("ant-key-123456", "keychain") if name == "anthropic" else (None, None))
    m = chat_agent.resolve_model(blank, "anthropic/claude-sonnet-4-5")
    assert type(m).__name__ == "LiteLlm" and m.model == "anthropic/claude-sonnet-4-5"


def test_ollama_needs_no_key(blank):
    blank.set("model.provider", "ollama")
    blank.set("model.name", "llama3.1")
    m = chat_agent.resolve_model(blank)
    assert m.model == "ollama_chat/llama3.1"


def test_unknown_provider_suggests(blank):
    with pytest.raises(chat_agent.NotConfigured, match='Did you mean "anthropic"'):
        chat_agent.resolve_model(blank, "antropic/claude")


def test_build_agent_with_georest_server(blank):
    agent, warnings = chat_agent.build_agent(blank, [servers.georest_server()], model=ScriptedLlm())
    assert warnings == []
    names = chat_agent.tool_names(agent)
    assert "inspect_asset" in names["georest"] and "map_control" in names["georest"]
    text = agent.instruction(None) if callable(agent.instruction) else agent.instruction
    assert "map_control" in text and "terminal" in text


def test_bad_server_is_dropped_with_a_warning(blank):
    bad = servers.ServerSpec("broken", [sys.executable, "-c", "import sys; sys.exit(3)"])
    agent, warnings = chat_agent.build_agent(blank, [bad, servers.georest_server()], model=ScriptedLlm())
    assert len(warnings) == 1 and "broken" in warnings[0]
    assert list(chat_agent.tool_names(agent)) == ["georest"]


def test_duplicate_tool_names_keep_the_first_server(blank):
    a = servers.georest_server()
    b = servers.georest_server()
    b.name = "georest2"
    agent, _ = chat_agent.build_agent(blank, [a, b], model=ScriptedLlm())
    names = chat_agent.tool_names(agent)
    assert "inspect_asset" in names["georest"] and "inspect_asset" not in names["georest2"]


def test_profiles_registry():
    assert "georest" in chat_agent.PROFILES
    chat_agent.register_profile("x-test", lambda: [], ["model", "google"])
    assert chat_agent.PROFILES["x-test"]["required_logins"] == ["model", "google"]
    del chat_agent.PROFILES["x-test"]
