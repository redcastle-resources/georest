import warnings

import pytest

keyring = pytest.importorskip("keyring")
from keyring.backend import KeyringBackend  # noqa: E402

from georest.chat import config  # noqa: E402


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store = {}

    def get_password(self, service, user):
        return self.store.get((service, user))

    def set_password(self, service, user, password):
        self.store[(service, user)] = password

    def delete_password(self, service, user):
        self.store.pop((service, user), None)


class BrokenKeyring(KeyringBackend):
    priority = 1

    def get_password(self, service, user):
        raise RuntimeError("no keychain here")

    def set_password(self, service, user, password):
        raise RuntimeError("no keychain here")

    def delete_password(self, service, user):
        raise RuntimeError("no keychain here")


@pytest.fixture
def mem(monkeypatch):
    previous = keyring.get_keyring()
    k = MemoryKeyring()
    keyring.set_keyring(k)
    monkeypatch.setattr(config, "_WARNED", False)
    yield k
    keyring.set_keyring(previous)


def test_config_round_trip(tmp_path):
    p = tmp_path / "config.toml"
    c = config.Config.load(p)
    assert c.get("model.provider") is None
    c.set("model.provider", "gemini")
    c.set("model.name", "gemini-2.5-flash")
    c.set("chat.approve", "ask")
    c.save()
    d = config.Config.load(p)
    assert d.get("model.provider") == "gemini" and d.get("model.name") == "gemini-2.5-flash"
    assert d.get("chat.approve") == "ask" and d.get("nope", 5) == 5


def test_config_rejects_unknown_key(tmp_path):
    c = config.Config.load(tmp_path / "c.toml")
    with pytest.raises(KeyError, match="model.provider"):
        c.set("model.provder", "x")


def test_env_beats_keyring(mem, monkeypatch):
    config.set_secret("gemini", "from-keyring-123")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert config.get_secret("gemini") == ("from-keyring-123", "keychain")
    monkeypatch.setenv("GEMINI_API_KEY", "from-env-456")
    assert config.get_secret("gemini") == ("from-env-456", "env GEMINI_API_KEY")
    config.delete_secret("gemini")
    monkeypatch.delenv("GEMINI_API_KEY")
    assert config.get_secret("gemini") == (None, None)


def test_broken_keyring_falls_back_to_env(monkeypatch):
    previous = keyring.get_keyring()
    keyring.set_keyring(BrokenKeyring())
    monkeypatch.setattr(config, "_WARNED", False)
    try:
        monkeypatch.setenv("OPENAI_API_KEY", "env-openai-789")
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            assert config.get_secret("openai") == ("env-openai-789", "env OPENAI_API_KEY")
            monkeypatch.delenv("OPENAI_API_KEY")
            assert config.get_secret("openai") == (None, None)
            assert config.get_secret("anthropic") == (None, None)
            assert not config.keyring_ok()
        assert sum("keychain" in str(x.message) for x in w) == 1
    finally:
        keyring.set_keyring(previous)


def test_unknown_secret_suggests():
    with pytest.raises(KeyError, match="gemini"):
        config.get_secret("gemni")
