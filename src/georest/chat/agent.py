"""The chat agent: one ADK agent over the attached MCP servers, with the chat
model of your choice (Gemini, Vertex AI, Anthropic, OpenAI, Ollama or any
OpenAI-compatible server).

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import asyncio
import os
import pathlib
from typing import Callable

from georest.agentkit.suggest import unknown

from . import config as _config
from .login import DEFAULT_MODELS, PROVIDERS
from .servers import ServerSpec, georest_server, server_env

#: how long a tool call may take (run_code, a big export) before it fails
TOOL_TIMEOUT = 1800
#: how long a server has to start and answer initialize
START_TIMEOUT = 120

PREAMBLE = """You are a geospatial data assistant in a terminal chat on the user's own computer
(georest chat). The person reads your answers in a terminal: write short Markdown, with
tables where they help. Files the tools write are on this computer; give their paths.
A map opens in the browser only when the person asks (they type /map); otherwise
check it (map_control check or test_layers) and describe it. Never ask for API keys,
tokens or passwords in the chat: sign-in happens outside it, with `georest login <target>`
(the person can type /login). Some tools ask the person before they run (code, writes,
opening a browser): if one is declined, say what you would have done and continue
without it."""


class NotConfigured(RuntimeError):
    """No chat model is set up; the message says how to set one up."""


def data_dir() -> pathlib.Path:
    """Where sessions, logs and outputs live (GEOREST_DATA_DIR overrides)."""
    if os.environ.get("GEOREST_DATA_DIR"):
        d = pathlib.Path(os.environ["GEOREST_DATA_DIR"])
    else:
        import platformdirs
        d = pathlib.Path(platformdirs.user_data_dir("georest", appauthor=False))
    d.mkdir(parents=True, exist_ok=True)
    return d


_NOT_SET = ("No chat model is set up. Run `georest login model`, or set GEMINI_API_KEY "
            "(or ANTHROPIC_API_KEY, OPENAI_API_KEY; GOOGLE_GENAI_USE_VERTEXAI=true with "
            "GOOGLE_CLOUD_PROJECT for Vertex AI; OLLAMA_API_BASE for Ollama) and run again.")


def _split(model: str | None, cfg) -> tuple[str | None, str | None]:
    """(provider, name) from ``--model`` (``provider/name`` or a bare name)."""
    if not model:
        return cfg.get("model.provider"), cfg.get("model.name")
    if "/" in model:
        provider, name = model.split("/", 1)
        if provider not in PROVIDERS:
            raise NotConfigured(unknown("model provider", provider, PROVIDERS))
        return provider, name
    low = model.lower()
    if low.startswith("claude"):
        return "anthropic", model
    if low.startswith(("gpt", "o1", "o3", "o4")):
        return "openai", model
    if low.startswith("gemini"):
        return ("vertex" if cfg.get("model.provider") == "vertex" else "gemini"), model
    return cfg.get("model.provider"), model


def _from_env() -> str | None:
    for provider, secret in (("gemini", "gemini"), ("anthropic", "anthropic"), ("openai", "openai")):
        if _config.get_secret(secret)[0]:
            return provider
    if os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true"):
        return "vertex"
    if os.environ.get("OLLAMA_API_BASE"):
        return "ollama"
    return None


def resolve_model(cfg, model: str | None = None):
    """The model for ADK: a Gemini name (Gemini, Vertex AI) or a LiteLlm.
    Raises :class:`NotConfigured` with what to do when nothing is set up."""
    provider, name = _split(model, cfg)
    provider = provider or _from_env()
    if not provider:
        raise NotConfigured(_NOT_SET)
    name = name or DEFAULT_MODELS.get(provider) or ""
    if not name:
        raise NotConfigured(f"No model name for {provider}: run `georest login model` or pass --model.")
    if provider == "gemini":
        key, _ = _config.get_secret("gemini")
        key = key or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise NotConfigured(_NOT_SET)
        # google-genai reads the key from the environment of this process;
        # MCP servers get an environment of their own without it
        if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
            os.environ["GEMINI_API_KEY"] = key
        os.environ.pop("GOOGLE_GENAI_USE_VERTEXAI", None)
        return name
    if provider == "vertex":
        project = cfg.get("google.project") or os.environ.get("GOOGLE_CLOUD_PROJECT")
        if not project:
            raise NotConfigured("Vertex AI needs a Google Cloud project: `georest login model` "
                                "(provider vertex) or set GOOGLE_CLOUD_PROJECT.")
        os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "true"
        os.environ["GOOGLE_CLOUD_PROJECT"] = project
        os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "global")
        return name
    from google.adk.models.lite_llm import LiteLlm
    if provider in ("anthropic", "openai"):
        key, _ = _config.get_secret(provider)
        if not key:
            raise NotConfigured(f"No {provider} API key: run `georest login model` or set "
                                f"{_config.SECRETS[provider]}.")
        return LiteLlm(model=f"{provider}/{name}", api_key=key)
    base = cfg.get("model.base_url") or os.environ.get("OLLAMA_API_BASE")
    if provider == "ollama":
        return LiteLlm(model=f"ollama_chat/{name}", api_base=base or "http://localhost:11434")
    if not base:
        raise NotConfigured("An OpenAI-compatible server needs its URL: `georest login model`.")
    key, _ = _config.get_secret("openai")
    return LiteLlm(model=f"openai/{name}", api_base=base, api_key=key or "none")


# -- servers ----------------------------------------------------------------

def _params(spec: ServerSpec):
    from mcp import StdioServerParameters
    return StdioServerParameters(command=spec.command[0], args=list(spec.command[1:]), env=server_env(spec))


def _errlog(spec: ServerSpec):
    logs = data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    return open(logs / f"{spec.name}.log", "a", encoding="utf-8")


async def _probe(spec: ServerSpec) -> dict:
    """Start the server once: its instructions and tool names."""
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    with _errlog(spec) as err:
        async with stdio_client(_params(spec), errlog=err) as (read, write):
            async with ClientSession(read, write) as session:
                init = await asyncio.wait_for(session.initialize(), START_TIMEOUT)
                tools = await asyncio.wait_for(session.list_tools(), START_TIMEOUT)
    return {"instructions": init.instructions or "", "tools": [t.name for t in tools.tools]}


def probe_servers(specs: list) -> tuple[list, list]:
    """``([(spec, info)], warnings)`` for the servers that start."""
    async def all_():
        return await asyncio.gather(*(asyncio.wait_for(_probe(s), START_TIMEOUT + 30) for s in specs),
                                    return_exceptions=True)
    results = _run(all_())
    ok, warnings = [], []
    for spec, res in zip(specs, results):
        if isinstance(res, BaseException):
            why = f"{type(res).__name__}: {res}".rstrip(": ")
            if "TaskGroup" in why or type(res).__name__.endswith("ExceptionGroup"):
                why = "it exited while starting"
            warnings.append(f"The {spec.name} MCP server did not start ({why}); its tools are not available. "
                            f"Its log: {data_dir() / 'logs' / (spec.name + '.log')}")
        else:
            ok.append((spec, res))
    return ok, warnings


def _run(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # called from inside a running loop (a notebook): run on a worker thread
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, coro).result()


# -- the agent --------------------------------------------------------------

def build_agent(cfg, servers: list, model=None, *, name: str = "georest", preamble: str = PREAMBLE,
                before_tool_callback: Callable | None = None, after_tool_callback: Callable | None = None):
    """``(agent, warnings)``: an LlmAgent over the servers that start. A tool
    name an earlier server already has is left out of a later one (a model
    rejects two tools with one name)."""
    from google.adk.agents import LlmAgent
    from google.adk.tools.mcp_tool import McpToolset, StdioConnectionParams

    llm = model if model is not None and not isinstance(model, str) else resolve_model(cfg, model)
    started, warnings = probe_servers(servers)
    toolsets, parts, seen = [], [preamble], set()
    for spec, info in started:
        keep = [t for t in info["tools"] if t not in seen]
        seen.update(keep)
        ts = McpToolset(connection_params=StdioConnectionParams(server_params=_params(spec), timeout=TOOL_TIMEOUT),
                        tool_filter=keep, errlog=_errlog(spec))
        ts._georest_server = spec.name  # noqa: SLF001 - for tool_names and /tools
        ts._georest_tools = keep  # noqa: SLF001
        toolsets.append(ts)
        if info["instructions"]:
            parts.append(f"# The {spec.name} tools\n\n{info['instructions']}")
    text = "\n\n".join(parts)
    agent = LlmAgent(name=name.replace("-", "_"), model=llm, description="Earth data chat",
                     # a provider, not a string: ADK fills {placeholders} in strings
                     # from the session, and the servers' instructions hold JSON
                     instruction=lambda _ctx, _t=text: _t,
                     tools=toolsets, before_tool_callback=before_tool_callback,
                     after_tool_callback=after_tool_callback)
    return agent, warnings


def tool_names(agent) -> dict:
    """``{server: [tool, ...]}`` for an agent from :func:`build_agent`."""
    return {getattr(ts, "_georest_server", "?"): list(getattr(ts, "_georest_tools", [])) for ts in agent.tools}


# -- profiles: georest's, and the ones other packages add (geeViz) ----------

PROFILES: dict = {}


def register_profile(name: str, servers_fn: Callable[[], list], required_logins: list) -> None:
    """Add a chat profile: ``servers_fn()`` gives its servers (first wins a
    tool name), ``required_logins`` the sign-ins it needs."""
    PROFILES[name] = {"servers": servers_fn, "required_logins": list(required_logins)}


register_profile("georest", lambda: [georest_server()], ["model"])
