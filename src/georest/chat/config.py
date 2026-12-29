"""The chat's settings (a TOML file) and secrets (the system keychain).

Secrets are read from the environment first, then from the keychain
(service "georest"). A keychain that cannot be used (headless Linux, a
locked keychain) gives one warning, and the environment alone is used.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import os
import pathlib
import sys
import warnings

#: secret name -> the environment variable that holds it
SECRETS = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
           "earthdata": "EARTHDATA_TOKEN", "usgs": "USGS_API_KEY", "maps": "GOOGLE_MAPS_API_KEY"}
#: the settings a config file may hold, and what each is
KEYS = {
    "model.provider": "gemini, vertex, anthropic, openai, ollama or openai-compatible",
    "model.name": "the model, for example gemini-2.5-flash or claude-sonnet-4-5",
    "model.base_url": "for ollama or an OpenAI-compatible server, its URL",
    "google.project": "the Google Cloud project (Vertex AI, Earth Engine)",
    "chat.approve": "ask (default) or auto: whether code and writes need your yes",
}
_SERVICE = "georest"
_WARNED = False


def _suggest(kind, name, choices):
    from georest.agentkit.suggest import unknown
    return unknown(kind, name, choices)


def config_path() -> pathlib.Path:
    import platformdirs
    return pathlib.Path(platformdirs.user_config_dir("georest", appauthor=False)) / "config.toml"


def _read_toml(path: pathlib.Path) -> dict:
    if sys.version_info >= (3, 11):
        import tomllib
    else:  # pragma: no cover
        import tomli as tomllib
    with open(path, "rb") as f:
        return tomllib.load(f)


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{s}"'


class Config:
    """Settings, as dotted keys (see :data:`KEYS`)."""

    def __init__(self, path: pathlib.Path, data: dict | None = None):
        self.path = pathlib.Path(path)
        self.data = data or {}

    @classmethod
    def load(cls, path=None) -> "Config":
        path = pathlib.Path(path) if path else config_path()
        return cls(path, _read_toml(path) if path.is_file() else {})

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for section in sorted(self.data):
            lines.append(f"[{section}]")
            for k in sorted(self.data[section]):
                lines.append(f"{k} = {_toml_value(self.data[section][k])}")
            lines.append("")
        self.path.write_text("\n".join(lines), encoding="utf-8")

    def get(self, key: str, default=None):
        section, _, name = key.partition(".")
        return self.data.get(section, {}).get(name, default)

    def set(self, key: str, value) -> None:
        if key not in KEYS:
            raise KeyError(_suggest("setting", key, list(KEYS)))
        section, _, name = key.partition(".")
        if value is None:
            self.data.get(section, {}).pop(name, None)
        else:
            self.data.setdefault(section, {})[name] = value


def _keyring_failed(exc: Exception) -> None:
    global _WARNED
    if not _WARNED:
        _WARNED = True
        warnings.warn(f"The system keychain is not available ({type(exc).__name__}: {exc}); "
                      "using environment variables only.", RuntimeWarning, stacklevel=3)


def keyring_ok() -> bool:
    """Whether the system keychain can be read."""
    try:
        import keyring
        keyring.get_password(_SERVICE, "__probe__")
        return True
    except Exception as exc:  # noqa: BLE001
        _keyring_failed(exc)
        return False


def _check(name: str) -> str:
    if name not in SECRETS:
        raise KeyError(_suggest("secret", name, list(SECRETS)))
    return SECRETS[name]


def get_secret(name: str) -> tuple[str | None, str | None]:
    """(value, where it came from): the environment first, then the keychain."""
    var = _check(name)
    if os.environ.get(var):
        return os.environ[var], f"env {var}"
    try:
        import keyring
        value = keyring.get_password(_SERVICE, name)
    except Exception as exc:  # noqa: BLE001
        _keyring_failed(exc)
        return None, None
    return (value, "keychain") if value else (None, None)


def set_secret(name: str, value: str) -> None:
    """Keep a secret in the system keychain (raises if there is none)."""
    _check(name)
    import keyring
    keyring.set_password(_SERVICE, name, value)


def delete_secret(name: str) -> None:
    """Remove a secret from the keychain (no error if it is not there)."""
    _check(name)
    try:
        import keyring
        keyring.delete_password(_SERVICE, name)
    except Exception:  # noqa: BLE001 - absent, or no keychain
        pass
