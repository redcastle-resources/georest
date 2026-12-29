"""Which credentials are set, and from where, without their values: what an
agent needs to know about which tools will work.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import os
from typing import Mapping

#: target -> the environment variables that configure it (any one is enough)
ENV = {
    "model": ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
              "GOOGLE_GENAI_USE_VERTEXAI", "OLLAMA_API_BASE"),
    "google": ("GOOGLE_APPLICATION_CREDENTIALS",),
    "earth_engine": ("GEE_PROJECT", "EE_PROXY_URL"),
    "esri": ("GEOREST_ESRI_TOKEN", "GEOREST_ESRI_PORTAL"),
    "earthdata": ("EARTHDATA_TOKEN",),
    "usgs": ("USGS_API_KEY",),
    "maps": ("GOOGLE_MAPS_API_KEY",),
    "s3": ("AWS_ACCESS_KEY_ID", "AWS_PROFILE"),
    "azure": ("AZURE_STORAGE_ACCOUNT_NAME", "AZURE_STORAGE_ACCOUNT", "AZURE_STORAGE_CONNECTION_STRING"),
}


def _adc() -> bool:
    """Google Application Default Credentials on this machine."""
    if os.name == "nt":
        root = os.environ.get("APPDATA", "")
        path = os.path.join(root, "gcloud", "application_default_credentials.json")
    else:
        path = os.path.expanduser("~/.config/gcloud/application_default_credentials.json")
    return os.path.isfile(path)


def _ee_file() -> bool:
    return os.path.isfile(os.path.expanduser("~/.config/earthengine/credentials"))


def _esri_saved() -> bool:
    try:
        from georest.esri import auth
        return auth.status() is not None
    except Exception:  # noqa: BLE001
        return False


def credential_report(environ: Mapping | None = None) -> dict:
    """``{target: {"configured": bool, "source": "env" | "adc" | "file" | "saved" | None}}``."""
    env = os.environ if environ is None else environ
    out = {}
    for target, names in ENV.items():
        hit = any(env.get(n) for n in names)
        out[target] = {"configured": hit, "source": "env" if hit else None}
    if environ is None:
        if not out["google"]["configured"] and _adc():
            out["google"] = {"configured": True, "source": "adc"}
        if not out["earth_engine"]["configured"] and _ee_file():
            out["earth_engine"] = {"configured": True, "source": "file"}
        if not out["esri"]["configured"] and _esri_saved():
            out["esri"] = {"configured": True, "source": "saved"}
    return out
