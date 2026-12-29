"""Sign in to a chat model and to the data services the tools use.

``georest login [target]`` keeps keys in the system keychain and settings in
the config file; environment variables always win over both, so CI and
containers need no sign-in at all.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import getpass as _getpass
import json
import os
import urllib.request

from georest.agentkit.suggest import unknown

from . import config

TARGETS = ["model", "google", "esri", "earthdata", "usgs", "maps"]
PROVIDERS = ["gemini", "vertex", "anthropic", "openai", "ollama", "openai-compatible"]
DEFAULT_MODELS = {"gemini": "gemini-2.5-flash", "vertex": "gemini-2.5-flash", "anthropic": "claude-sonnet-4-5",
                  "openai": "gpt-5", "ollama": "llama3.1", "openai-compatible": ""}
#: providers whose key is a secret, and its name in config.SECRETS
PROVIDER_SECRET = {"gemini": "gemini", "anthropic": "anthropic", "openai": "openai", "openai-compatible": "openai"}
#: data targets that are one key
KEY_TARGETS = {"earthdata": ("earthdata", "an Earthdata Login token (urs.earthdata.nasa.gov, Generate Token)"),
               "usgs": ("usgs", "a USGS API key (ERS / M2M)"),
               "maps": ("maps", "a Google Maps Platform API key (Map Tiles, Street View)")}
HELP = {
    "model": "the chat model: Gemini (API key), Vertex AI (Google Cloud project), Anthropic, OpenAI, "
             "a local Ollama or any OpenAI-compatible server",
    "google": "Google Cloud and Earth Engine (application default credentials)",
    "esri": "ArcGIS Online or Enterprise (browser sign-in), for secured layers",
    "earthdata": "NASA Earthdata (HLS, GEDI, ...)",
    "usgs": "USGS EarthExplorer (M2M)",
    "maps": "Google Maps Platform (3D tiles, Street View)",
}


def _ask_choice(prompt, label, choices, default):
    while True:
        answer = (prompt(f"{label} [{default}]: ") or "").strip() or default
        if answer in choices:
            return answer
        print(unknown(label.lower(), answer, choices))


def _store_key(secret: str, value: str) -> bool:
    try:
        config.set_secret(secret, value)
        return True
    except Exception as exc:  # noqa: BLE001 - no keychain
        print(f"Could not save it in the system keychain ({type(exc).__name__}). "
              f"Set {config.SECRETS[secret]} in your environment instead.")
        return False


def _not_interactive(target: str) -> int:
    if target == "model":
        print("No terminal to ask in. Set one of: GEMINI_API_KEY (Gemini), ANTHROPIC_API_KEY, OPENAI_API_KEY; "
              "or GOOGLE_GENAI_USE_VERTEXAI=true with GOOGLE_CLOUD_PROJECT (Vertex AI); "
              "or OLLAMA_API_BASE for a local Ollama. Then pick one with --model.")
    elif target in KEY_TARGETS:
        print(f"No terminal to ask in. Set {config.SECRETS[KEY_TARGETS[target][0]]} in the environment.")
    elif target == "google":
        print("No terminal to ask in. Set GOOGLE_APPLICATION_CREDENTIALS to a service account key file, "
              "or run `gcloud auth application-default login` where there is a browser.")
    else:
        print("No terminal to ask in. Set GEOREST_ESRI_TOKEN (and GEOREST_ESRI_PORTAL) in the environment.")
    return 3


def _login_model(prompt, getpass) -> int:
    cfg = config.Config.load()
    provider = _ask_choice(prompt, "Provider", PROVIDERS, cfg.get("model.provider") or "gemini")
    default = DEFAULT_MODELS[provider] if provider != cfg.get("model.provider") else \
        (cfg.get("model.name") or DEFAULT_MODELS[provider])
    name = (prompt(f"Model [{default}]: ") or "").strip() or default
    if not name:
        print("A model name is needed (the name your server lists).")
        return 1
    cfg.set("model.provider", provider)
    cfg.set("model.name", name)
    if provider in ("ollama", "openai-compatible"):
        url_default = cfg.get("model.base_url") or ("http://localhost:11434" if provider == "ollama"
                                                    else "http://localhost:1234/v1")
        cfg.set("model.base_url", (prompt(f"Server URL [{url_default}]: ") or "").strip() or url_default)
    if provider == "vertex":
        project = (prompt(f"Google Cloud project [{cfg.get('google.project') or ''}]: ") or "").strip() \
            or cfg.get("google.project")
        if not project:
            print("Vertex AI needs a Google Cloud project.")
            return 1
        cfg.set("google.project", project)
        print("Vertex AI uses your Google sign-in: run `georest login google` if you have not.")
    needs_key = provider in ("gemini", "anthropic", "openai")
    if provider == "openai-compatible":
        needs_key = (prompt("Does the server need an API key? [y/N]: ") or "").strip().lower().startswith("y")
    if needs_key:
        secret = PROVIDER_SECRET[provider]
        key = getpass(f"{provider} API key (input hidden): ").strip()
        if not key:
            print("No key given; nothing saved.")
            return 1
        _store_key(secret, key)
    cfg.save()
    print(f"Chat model: {provider} {name}. Saved in {cfg.path}.")
    return 0


def _login_google(interactive) -> int:
    try:
        from geeViz import eeAuth
    except Exception:  # noqa: BLE001 - geeViz is optional for georest
        print("Run `gcloud auth application-default login` (install the Google Cloud CLI first: "
              "https://cloud.google.com/sdk/docs/install). georest's Google tools use those credentials.")
        return 0
    try:
        info = eeAuth.robust_init(verbose=True, interactive=interactive)
    except Exception as exc:  # noqa: BLE001
        print(f"Earth Engine sign-in failed: {type(exc).__name__}: {exc}")
        return 1
    print(f"Earth Engine is ready{': project ' + str(info.get('project')) if isinstance(info, dict) and info.get('project') else ''}.")
    return 0


def _login_esri() -> int:
    from georest.esri import auth
    try:
        info = auth.login(persist=True)
    except Exception as exc:  # noqa: BLE001
        print(f"ArcGIS sign-in failed: {type(exc).__name__}: {exc}\n"
              "It needs a registered app: set GEOREST_ESRI_CLIENT_ID (and GEOREST_ESRI_PORTAL for your org).")
        return 1
    print(f"Signed in to {info.get('portal', 'ArcGIS')} as {info.get('username', 'you')}.")
    return 0


def login(target: str | None = None, *, interactive: bool = True, prompt=input, getpass=_getpass.getpass) -> int:
    """Sign in to ``target`` (default: the chat model). Returns an exit code:
    0 done, 1 failed, 2 unknown target, 3 needs a terminal."""
    target = target or "model"
    if target not in TARGETS:
        print(unknown("sign-in target", target, TARGETS))
        return 2
    if not interactive and target != "google":
        return _not_interactive(target)
    if target == "model":
        return _login_model(prompt, getpass)
    if target == "google":
        return _login_google(interactive)
    if target == "esri":
        return _login_esri()
    secret, what = KEY_TARGETS[target]
    key = getpass(f"{what} (input hidden): ").strip()
    if not key:
        print("Nothing given; nothing saved.")
        return 1
    return 0 if _store_key(secret, key) else 1


def logout(target: str) -> int:
    """Forget what ``login(target)`` saved (environment variables stay)."""
    if target not in TARGETS:
        print(unknown("sign-in target", target, TARGETS))
        return 2
    if target == "model":
        for secret in ("gemini", "anthropic", "openai"):
            config.delete_secret(secret)
    elif target in KEY_TARGETS:
        config.delete_secret(KEY_TARGETS[target][0])
    elif target == "esri":
        from georest.esri import auth
        auth.logout()
    else:
        print("Google credentials belong to the Google Cloud CLI: `gcloud auth application-default revoke`.")
    return 0


def _http_ok(url, headers) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as r:
            return r.status == 200, f"HTTP {r.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _model_row(cfg, check) -> dict:
    provider = cfg.get("model.provider")
    env_provider = next((p for p, s in (("gemini", "gemini"), ("anthropic", "anthropic"), ("openai", "openai"))
                         if os.environ.get(config.SECRETS[s])), None)
    provider = provider or env_provider or ("vertex" if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI") else None) \
        or ("ollama" if os.environ.get("OLLAMA_API_BASE") else None)
    row = {"target": "model", "configured": False, "source": None, "ok": None,
           "detail": "not set: run `georest login model`"}
    if not provider:
        return row
    name = cfg.get("model.name") or DEFAULT_MODELS.get(provider, "")
    row["detail"] = f"{provider} {name}".strip()
    key = None
    if provider in PROVIDER_SECRET:
        key, row["source"] = config.get_secret(PROVIDER_SECRET[provider])
        row["configured"] = bool(key) or provider == "openai-compatible"
    elif provider == "vertex":
        row["configured"] = bool(cfg.get("google.project") or os.environ.get("GOOGLE_CLOUD_PROJECT"))
        row["source"] = "config" if cfg.get("google.project") else ("env GOOGLE_CLOUD_PROJECT" if row["configured"] else None)
    else:
        row["configured"], row["source"] = True, "config" if cfg.get("model.base_url") else "env OLLAMA_API_BASE"
    if check and row["configured"]:
        if provider == "gemini":
            row["ok"], why = _http_ok("https://generativelanguage.googleapis.com/v1beta/models", {"x-goog-api-key": key})
        elif provider == "anthropic":
            row["ok"], why = _http_ok("https://api.anthropic.com/v1/models",
                                      {"x-api-key": key, "anthropic-version": "2023-06-01"})
        elif provider == "openai":
            row["ok"], why = _http_ok("https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"})
        elif provider == "ollama":
            base = cfg.get("model.base_url") or os.environ.get("OLLAMA_API_BASE") or "http://localhost:11434"
            row["ok"], why = _http_ok(base.rstrip("/") + "/api/tags", {})
        else:
            why = "not checked"
        row["detail"] += f" ({why})"
    return row


def auth_status(check: bool = True) -> list[dict]:
    """One row per sign-in target: ``{target, configured, source, ok, detail}``.
    Never a value. ``check`` asks each service whether the credential works."""
    from georest.agentkit.credentials import credential_report
    cfg = config.Config.load()
    report = credential_report()
    rows = [_model_row(cfg, check)]
    g = report.get("google", {})
    ee = report.get("earth_engine", {})
    rows.append({"target": "google", "configured": bool(g.get("configured") or ee.get("configured")),
                 "source": g.get("source") or ee.get("source"), "ok": None,
                 "detail": "Google Cloud credentials" + (" and Earth Engine" if ee.get("configured") else "")
                 if g.get("configured") or ee.get("configured") else "not set: run `georest login google`"})
    esri = report.get("esri", {})
    row = {"target": "esri", "configured": bool(esri.get("configured")), "source": esri.get("source"), "ok": None,
           "detail": "signed in" if esri.get("configured") else "not signed in (public layers need no sign-in)"}
    if check and row["configured"]:
        try:
            from georest.esri import auth
            st = auth.status()
            row["ok"] = bool(st)
            row["detail"] = f"{st.get('username', '')} at {st.get('portal', '')}".strip() if st else "sign-in expired"
        except Exception as exc:  # noqa: BLE001
            row["ok"], row["detail"] = False, f"{type(exc).__name__}"
    rows.append(row)
    for target in ("earthdata", "usgs", "maps"):
        value, source = config.get_secret(KEY_TARGETS[target][0])
        rows.append({"target": target, "configured": bool(value), "source": source, "ok": None,
                     "detail": HELP[target] if value else f"not set: run `georest login {target}`"})
    return rows


def status_json(check: bool = True) -> str:
    return json.dumps(auth_status(check), indent=2)
