"""The help for every command: one source for ``--help``, ``georest help X``
and the chat's ``/help``.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

EXIT_CODES = [("0", "done"), ("1", "failed (the message says why)"), ("2", "a mistyped command, flag or value"),
              ("3", "not set up yet (no chat model, or a sign-in that needs a terminal)")]

#: command -> summary, usage, flags (flag, value, default, env, what), examples
HELP = {
    "georest": {
        "summary": "Earth data from a terminal: chat with a model that has georest's tools, "
                   "and sign in to the services they use.",
        "usage": "{prog} <command> [options]",
        "flags": [("-h, --help", "", "", "", "this help"),
                  ("--version", "", "", "", "the version")],
        "commands": [("chat", "chat with a model that has the tools (the default command)"),
                     ("login", "sign in to a chat model or a data service"),
                     ("logout", "forget a sign-in"),
                     ("auth", "what is signed in, and whether it works"),
                     ("help", "help for one command")],
        "examples": ["{prog} login model", "{prog} chat", '{prog} chat -p "Find lidar over Missoula, MT"',
                     "{prog} auth"],
    },
    "chat": {
        "summary": "Chat with a model that has the tools: find data, inspect it, map it, look at the "
                   "results. Type /help in the chat for its commands.",
        "usage": "{prog} chat [--model M] [--resume [ID]] [--approve ask|auto] [--open-maps] [--no-geeviz] "
                 "[-p PROMPT]",
        "flags": [
            ("--model", "M", "the configured model", "",
             "the chat model: a name (gemini-2.5-flash, claude-sonnet-4-5, gpt-5) or provider/name "
             "(gemini, vertex, anthropic, openai, ollama, openai-compatible)"),
            ("--resume", "[ID]", "a new session", "",
             "reopen a past session, the last one without an ID (/sessions lists them)"),
            ("--approve", "ask|auto", "ask", "config chat.approve",
             "whether running code, changing assets and opening a browser ask first"),
            ("--open-maps", "", "off", "", "open maps in the browser as soon as they are made"),
            ("--no-geeviz", "", "off", "", "geeviz chat only: leave out the geeViz and Earth Engine tools"),
            ("-p, --prompt", "PROMPT", "", "",
             "ask one question, print the answer and exit (for scripts; tools that ask are declined "
             "unless --approve auto)"),
            ("-h, --help", "", "", "", "this help"),
        ],
        "env": [("GEMINI_API_KEY", "a Gemini key (wins over the keychain)"),
                ("ANTHROPIC_API_KEY, OPENAI_API_KEY", "keys for those providers"),
                ("GOOGLE_GENAI_USE_VERTEXAI, GOOGLE_CLOUD_PROJECT", "Vertex AI"),
                ("OLLAMA_API_BASE", "a local Ollama"),
                ("GEOREST_DATA_DIR", "where sessions, logs and outputs go")],
        "examples": ["{prog} chat", "{prog} chat --model anthropic/claude-sonnet-4-5",
                     "{prog} chat --resume", '{prog} chat -p "What land cover data covers Utah?"'],
    },
    "login": {
        "summary": "Sign in to a chat model or a data service. Keys go to the system keychain, settings to "
                   "the config file; environment variables always win over both.",
        "usage": "{prog} login [TARGET]",
        "flags": [("TARGET", "", "model", "",
                   "model, google (Earth Engine and Google Cloud), esri (ArcGIS), earthdata (NASA), usgs, "
                   "maps (Google Maps)"),
                  ("-h, --help", "", "", "", "this help")],
        "examples": ["{prog} login", "{prog} login google", "{prog} login earthdata"],
    },
    "logout": {
        "summary": "Forget what login saved for a target (environment variables stay).",
        "usage": "{prog} logout TARGET",
        "flags": [("TARGET", "", "", "", "model, google, esri, earthdata, usgs or maps"),
                  ("-h, --help", "", "", "", "this help")],
        "examples": ["{prog} logout model"],
    },
    "auth": {
        "summary": "Each sign-in: set up or not, from where, and whether the service accepts it.",
        "usage": "{prog} auth [status] [--no-check] [--json]",
        "flags": [("--no-check", "", "off", "", "do not ask the services; only say what is set up"),
                  ("--json", "", "off", "", "print JSON (one object per sign-in; never a key)"),
                  ("-h, --help", "", "", "", "this help")],
        "examples": ["{prog} auth", "{prog} auth --json --no-check"],
    },
    "help": {
        "summary": "Help for one command (the same as its --help).",
        "usage": "{prog} help [COMMAND]",
        "flags": [("COMMAND", "", "", "", "chat, login, logout, auth or help"),
                  ("-h, --help", "", "", "", "this help")],
        "examples": ["{prog} help chat"],
    },
}


def render(command: str, prog: str = "georest") -> str:
    """The help text for ``command`` ("georest" for the top level)."""
    h = HELP[command]
    lines = [f"usage: {h['usage'].format(prog=prog)}", "", h["summary"].replace("georest's", f"{prog}'s"), ""]
    if h.get("commands"):
        lines.append("Commands:")
        lines += [f"  {n:<10} {d}" for n, d in h["commands"]]
        lines.append("")
    lines.append("Options:")
    for flag, value, default, env, what in h["flags"]:
        head = f"{flag} {value}".strip()
        extra = "; ".join(x for x in (f"default: {default}" if default else "", f"from {env}" if env else "") if x)
        lines.append(f"  {head:<22} {what}" + (f" ({extra})" if extra else ""))
    if h.get("env"):
        lines += ["", "Environment:"] + [f"  {n:<22} {d}" if len(n) <= 22 else f"  {n}\n  {'':<22} {d}"
                                         for n, d in h["env"]]
    lines += ["", "Examples:"] + [f"  {e.format(prog=prog)}" for e in h["examples"]]
    lines += ["", "Exit codes:"] + [f"  {c}  {d}" for c, d in EXIT_CODES]
    return "\n".join(lines) + "\n"
