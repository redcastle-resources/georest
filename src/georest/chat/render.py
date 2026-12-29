"""How the chat looks in a terminal: Markdown answers, one line per tool call,
tables of sign-ins.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import json


def make_console(**kwargs):
    from rich.console import Console
    return Console(highlight=False, **kwargs)


def markdown(console, text: str) -> None:
    from rich.markdown import Markdown
    console.print(Markdown(text))


def _arg(v) -> str:
    """One argument in a tool line: a short value as is, a long one by size
    (the whole call is in /show)."""
    s = v if isinstance(v, str) else json.dumps(v, default=str)
    if "\n" in s:
        return f"<{s.count(chr(10)) + 1} lines>"
    return repr(v) if len(s) <= 60 else f"<{len(s)} characters>"


def tool_line(n: int, name: str, args: dict, status: str = "") -> str:
    inner = ", ".join(f"{k}={_arg(v)}" for k, v in (args or {}).items())
    return f"[dim]#{n}[/dim] [bold]{name}[/bold]({inner}){'  ' + status if status else ''}"


def show_call(console, n: int, call: dict) -> None:
    """Everything about tool call ``n``: its arguments and its whole result."""
    from rich.syntax import Syntax
    console.print(f"[bold]#{n} {call['name']}[/bold]")
    args = dict(call.get("args") or {})
    code = args.pop("code", None)
    console.print(Syntax(json.dumps(args, indent=2, default=str), "json", word_wrap=True))
    if code:
        console.print(Syntax(code, "python", line_numbers=True, word_wrap=True))
    result = call.get("result")
    if result is not None:
        text = result if isinstance(result, str) else json.dumps(result, indent=2, default=str)
        console.print(Syntax(text, "json", word_wrap=True))


def code_block(console, code: str) -> None:
    from rich.syntax import Syntax
    console.print(Syntax(code, "python", line_numbers=True, word_wrap=True))


def auth_table(console, rows: list) -> None:
    from rich.table import Table
    t = Table("sign-in", "set up", "from", "works", "detail")
    for r in rows:
        ok = {True: "[green]yes[/green]", False: "[red]no[/red]", None: ""}[r["ok"]]
        t.add_row(r["target"], "yes" if r["configured"] else "no", r["source"] or "", ok, r["detail"] or "")
    console.print(t)
