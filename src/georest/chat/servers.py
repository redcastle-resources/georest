"""The MCP servers a chat starts, and the environment each one gets.

A server gets the basics a process needs (PATH, home, temp folders) and the
credentials its own tools use. It never gets a chat model's API key: those
stay in the chat process.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Mapping

from . import config

#: what any process needs to run (and to find certificates and proxies)
BASE_KEYS = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "HOME", "USERPROFILE",
             "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "TEMP", "TMP", "TMPDIR",
             "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
             "LANG", "LC_ALL", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "HTTP_PROXY", "HTTPS_PROXY",
             "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "PROJ_LIB", "PROJ_DATA", "GDAL_DATA",
             "GEOREST_OUTPUT_DIR", "VIRTUAL_ENV")
#: data credentials: what georest's tools read
GEOREST_KEYS = ("EARTHDATA_TOKEN", "USGS_API_KEY", "GOOGLE_MAPS_API_KEY",
                "GEOREST_ESRI_TOKEN", "GEOREST_ESRI_PORTAL", "GEOREST_ESRI_CLIENT_ID",
                "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "CLOUDSDK_CONFIG", "GEE_PROJECT",
                "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_REGION",
                "AWS_DEFAULT_REGION", "AWS_NO_SIGN_REQUEST",
                "AZURE_STORAGE_ACCOUNT_NAME", "AZURE_STORAGE_ACCOUNT", "AZURE_STORAGE_ACCOUNT_KEY",
                "AZURE_STORAGE_SAS_TOKEN", "AZURE_STORAGE_CONNECTION_STRING")
#: chat model keys: never passed to a server, whatever a spec asks for
MODEL_KEYS = frozenset({config.SECRETS["gemini"], config.SECRETS["anthropic"], config.SECRETS["openai"],
                        "GOOGLE_API_KEY", "GOOGLE_GENAI_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY"})
_SECRET_FOR_VAR = {var: name for name, var in config.SECRETS.items()}


@dataclass
class ServerSpec:
    """How to start one MCP server over stdio."""
    name: str
    command: list
    env_keys: tuple = ()
    required: bool = False
    #: extra variables set for this server only (not secrets)
    env: dict = field(default_factory=dict)


def georest_server() -> ServerSpec:
    """georest's MCP server, local: it may read local files and write outputs."""
    return ServerSpec("georest", [sys.executable, "-m", "georest.mcp.server", "--local"], GEOREST_KEYS,
                      required=True)


def server_env(spec: ServerSpec, base: Mapping | None = None) -> dict:
    """The environment for ``spec``: the basics, plus its own credentials from
    ``base`` (default the environment) or the keychain. Never a model key."""
    base = os.environ if base is None else base
    env = {k: base[k] for k in BASE_KEYS if base.get(k)}
    for key in spec.env_keys:
        if key in MODEL_KEYS:
            continue
        if base.get(key):
            env[key] = base[key]
        elif key in _SECRET_FOR_VAR:
            value, _ = config.get_secret(_SECRET_FOR_VAR[key])
            if value:
                env[key] = value
    env.update({k: v for k, v in spec.env.items() if k not in MODEL_KEYS})
    env["PYTHONIOENCODING"] = "utf-8"
    return env
