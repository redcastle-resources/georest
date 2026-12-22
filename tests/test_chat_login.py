import logging

import pytest

pytest.importorskip("keyring")
import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402

from georest.chat import config, login, redact, servers  # noqa: E402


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


@pytest.fixture
def home(monkeypatch, tmp_path):
    previous = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    monkeypatch.setattr(config, "config_path", lambda: tmp_path / "config.toml")
    for var in list(config.SECRETS.values()) + ["GOOGLE_API_KEY"]:
        monkeypatch.delenv(var, raising=False)
    yield tmp_path
    keyring.set_keyring(previous)


def test_redactor_masks():
    r = redact.Redactor(["sk-abcdef123", "abc"])
    assert r.redact("key sk-abcdef123 and abc") == "key **** and abc"


def test_log_filter_masks(caplog):
    r = redact.Redactor(["topsecret-99"])
    redact.install_log_filter(r)
    try:
        with caplog.at_level(logging.INFO):
            logging.getLogger("x.y").info("using %s now", "topsecret-99")
        assert "topsecret-99" not in caplog.text and "****" in caplog.text
    finally:
        redact.uninstall_log_filter()


def test_server_env_never_has_model_keys(home):
    base = {"PATH": "/bin", "GEMINI_API_KEY": "g-key-123456", "ANTHROPIC_API_KEY": "a-key-123456",
            "GOOGLE_API_KEY": "google-key-1234", "EARTHDATA_TOKEN": "ed-token-123", "RANDOM_THING": "x"}
    env = servers.server_env(servers.georest_server(), base=base)
    assert env["PATH"] == "/bin" and env["EARTHDATA_TOKEN"] == "ed-token-123"
    for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "RANDOM_THING"):
        assert k not in env


def test_server_env_takes_keychain_secrets(home):
    config.set_secret("usgs", "usgs-key-12345")
    env = servers.server_env(servers.georest_server(), base={"PATH": "/bin"})
    assert env["USGS_API_KEY"] == "usgs-key-12345"


def test_georest_server_is_local():
    spec = servers.georest_server()
    assert spec.command[1:] == ["-m", "georest.mcp.server", "--local"] and spec.required


def test_login_unknown_target(home, capsys):
    assert login.login("modl") == 2
    assert 'Did you mean "model"' in capsys.readouterr().out


def test_model_login_stores_provider_and_key(home):
    answers = iter(["gemini", ""])
    assert login.login("model", prompt=lambda _: next(answers), getpass=lambda _: "gem-key-123456") == 0
    c = config.Config.load()
    assert c.get("model.provider") == "gemini" and c.get("model.name") == login.DEFAULT_MODELS["gemini"]
    assert config.get_secret("gemini") == ("gem-key-123456", "keychain")


def test_model_login_bad_provider_asks_again(home, capsys):
    answers = iter(["antropic", "anthropic", "claude-sonnet-4-5"])
    assert login.login("model", prompt=lambda _: next(answers), getpass=lambda _: "ant-key-123456") == 0
    assert 'Did you mean "anthropic"' in capsys.readouterr().out
    assert config.Config.load().get("model.name") == "claude-sonnet-4-5"


def test_login_not_interactive_says_what_to_set(home, capsys):
    assert login.login("earthdata", interactive=False) == 3
    assert "EARTHDATA_TOKEN" in capsys.readouterr().out


def test_auth_status_rows_have_no_values(home):
    config.set_secret("maps", "maps-key-123456")
    rows = login.auth_status(check=False)
    assert [r["target"] for r in rows] == login.TARGETS
    assert all(set(r) == {"target", "configured", "source", "ok", "detail"} for r in rows)
    maps = next(r for r in rows if r["target"] == "maps")
    assert maps["configured"] and maps["source"] == "keychain"
    assert "maps-key-123456" not in repr(rows)


def test_logout_removes(home):
    config.set_secret("usgs", "usgs-key-12345")
    assert login.logout("usgs") == 0
    assert config.get_secret("usgs") == (None, None)
