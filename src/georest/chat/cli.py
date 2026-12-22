"""The ``georest`` command: chat, login, logout, auth, help.

``geeviz`` is the same command with the geeViz profile (geeViz.cli).

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from georest.agentkit.suggest import unknown

from . import help as _help

COMMANDS = ["chat", "login", "logout", "auth", "help"]


class _Usage(Exception):
    """A mistyped command line (exit 2)."""


class _Parser(argparse.ArgumentParser):
    """argparse with "did you mean" and our own help."""

    def __init__(self, *a, help_key="georest", prog_name="georest", **k):
        super().__init__(*a, add_help=False, **k)
        self.help_key, self.prog_name = help_key, prog_name
        self.add_argument("-h", "--help", action="store_true")

    def error(self, message):
        import re
        flag = re.search(r"unrecognized arguments: (\S+)", message)
        if flag:
            options = [o for a in self._actions for o in a.option_strings]
            raise _Usage(unknown("option", flag.group(1).split("=")[0], options))
        choice = re.search(r"argument (\S+): invalid choice: '([^']*)' \(choose from (.*)\)", message)
        if choice:
            choices = [c.strip(" '\"") for c in choice.group(3).split(",")]
            raise _Usage(unknown(f"value for {choice.group(1)}", choice.group(2), choices))
        raise _Usage(f"{message}. See `{self.prog_name} {'' if self.help_key == 'georest' else self.help_key + ' '}"
                     f"--help`.")


def build_parser(prog: str = "georest") -> _Parser:
    p = _Parser(prog=prog, prog_name=prog)
    p.add_argument("--version", action="store_true")
    sub = p.add_subparsers(dest="command", parser_class=_Parser)
    c = sub.add_parser("chat", help_key="chat", prog_name=prog)
    c.add_argument("--model")
    c.add_argument("--resume", nargs="?", const="last")
    c.add_argument("--approve", choices=["ask", "auto"])
    c.add_argument("--open-maps", action="store_true")
    c.add_argument("--no-geeviz", action="store_true")
    c.add_argument("-p", "--prompt")
    for name in ("login", "logout"):
        s = sub.add_parser(name, help_key=name, prog_name=prog)
        s.add_argument("target", nargs="?")
    a = sub.add_parser("auth", help_key="auth", prog_name=prog)
    a.add_argument("action", nargs="?", choices=["status"], default="status")
    a.add_argument("--no-check", action="store_true")
    a.add_argument("--json", action="store_true")
    h = sub.add_parser("help", help_key="help", prog_name=prog)
    h.add_argument("topic", nargs="?")
    return p


def subparser(parser, name):
    for action in parser._actions:  # noqa: SLF001
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            return action.choices[name]
    raise KeyError(name)


def _secrets_redactor():
    from . import config
    from .redact import Redactor, install_log_filter
    values = [config.get_secret(n)[0] for n in config.SECRETS] + [os.environ.get("GOOGLE_API_KEY")]
    r = Redactor(v for v in values if v)
    install_log_filter(r)
    return r


def _chat(args, prog, profile) -> int:
    if sys.version_info < (3, 11):
        print(f"{prog} chat needs Python 3.11 or newer (Google's agent kit does); this is "
              f"{sys.version.split()[0]}.", file=sys.stderr)
        return 1
    try:
        import google.adk  # noqa: F401
    except ImportError:
        print(f'{prog} chat needs its extra: pip install "{"geeViz" if profile == "geeviz" else "georest"}[chat]"',
              file=sys.stderr)
        return 1
    import warnings
    # ADK marks features it is still changing; that is for its developers, not a chat
    warnings.filterwarnings("ignore", message=r"\[EXPERIMENTAL\]")
    from . import agent as chat_agent
    from . import config, login, repl
    cfg = config.Config.load()
    tty = sys.stdin.isatty() and args.prompt is None
    try:
        chat_agent.resolve_model(cfg, args.model)
    except chat_agent.NotConfigured as exc:
        if not tty:
            print(str(exc), file=sys.stderr)
            return 3
        print(f"{exc}\nLet's set one up now.")
        if login.login("model") != 0:
            return 3
        cfg = config.Config.load()
    approve = args.approve or cfg.get("chat.approve") or "ask"
    info = chat_agent.PROFILES[profile]
    servers = [s for s in info["servers"]() if not (args.no_geeviz and s.name == "geeviz")]
    for target in info["required_logins"]:
        row = next((r for r in login.auth_status(check=False) if r["target"] == target), None)
        if row and not row["configured"] and not (args.no_geeviz and target == "google"):
            print(f"Not signed in to {target}: some tools will fail. Run `{prog} login {target}`.", file=sys.stderr)
    _secrets_redactor()
    data = chat_agent.data_dir()
    if args.resume:
        db = data / "sessions.db"
        session_id = args.resume if args.resume != "last" else _last_session(db, profile)
        if not session_id:
            print("No past session to resume; starting a new one.", file=sys.stderr)
    else:
        session_id = None
    import uuid
    sid = session_id or uuid.uuid4().hex[:12]
    os.environ["GEOREST_OUTPUT_DIR"] = str(data / "outputs" / sid)
    if args.prompt is not None:
        return repl.run_once(args.prompt, cfg, servers=servers, model=args.model, approve=approve, profile=profile)
    agent, warnings = chat_agent.build_agent(cfg, servers, model=args.model, name=profile)
    chat = repl.Chat(agent, cfg, approve=approve, open_maps=args.open_maps, session_id=sid, profile=profile,
                     app_name=profile, warnings=warnings)
    chat._resumed = session_id is not None  # noqa: SLF001
    try:
        return asyncio.run(chat.run())
    except KeyboardInterrupt:
        return 0


def _last_session(db, profile):
    if not db.is_file():
        return None
    import sqlite3
    try:
        with sqlite3.connect(db) as con:
            row = con.execute("SELECT id FROM sessions WHERE app_name = ? ORDER BY update_time DESC LIMIT 1",
                              (profile,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def main(argv=None, *, profile: str = "georest") -> int:
    """The ``georest`` (or ``geeviz``) command. Returns the exit code."""
    prog = "geeviz" if profile == "geeviz" else "georest"
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not argv[0].startswith("-") and argv[0] not in COMMANDS:
        print(unknown("command", argv[0], COMMANDS) + f" See `{prog} --help`.", file=sys.stderr)
        return 2
    parser = build_parser(prog)
    try:
        args, extra = parser.parse_known_args(argv)
        if extra:
            own = subparser(parser, args.command) if args.command else parser
            options = [o for a in own._actions for o in a.option_strings]  # noqa: SLF001
            raise _Usage(unknown("option", extra[0].split("=")[0], options))
    except _Usage as exc:
        print(str(exc), file=sys.stderr)
        return 2
    command = args.command
    if args.help or command is None and not getattr(args, "version", False) and not argv:
        print(_help.render(command or "georest", prog), end="")
        return 0
    if getattr(args, "version", False) and command is None:
        import georest
        print(f"{prog} (georest {georest.__version__})")
        return 0
    if command == "help":
        topic = args.topic or "georest"
        if topic not in _help.HELP:
            print(unknown("command", topic, COMMANDS), file=sys.stderr)
            return 2
        print(_help.render(topic, prog), end="")
        return 0
    if command == "chat":
        return _chat(args, prog, profile)
    from . import login
    if command == "login":
        return login.login(args.target, interactive=sys.stdin.isatty())
    if command == "logout":
        if not args.target:
            print(f"Which sign-in? {prog} logout <{'|'.join(login.TARGETS)}>", file=sys.stderr)
            return 2
        return login.logout(args.target)
    rows = login.auth_status(check=not args.no_check)
    if args.json:
        import json
        print(json.dumps(rows, indent=2))
    else:
        from .render import auth_table, make_console
        auth_table(make_console(), rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
