"""The chat loop: ask, watch the tools work, approve what changes things.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import signal
import sys
import threading
import uuid

from georest.agentkit.suggest import unknown

from . import render

#: tools that ask before they run (plus map_control when it opens a browser)
ASK_TOOLS = {"run_code", "manage_asset"}
_BROWSER_ACTIONS = {"view"}
USER_ID = "local"


def _needs_approval(name: str, args: dict) -> bool:
    if name in ASK_TOOLS:
        return True
    return name == "map_control" and str((args or {}).get("action", "")).split(",")[0].strip() in _BROWSER_ACTIONS


class Chat:
    """One chat in a terminal over an ADK agent."""

    def __init__(self, agent, config, *, approve: str = "ask", open_maps: bool = False, console=None,
                 input_fn=None, db_path=None, session_id: str | None = None, app_name: str = "georest",
                 profile: str = "georest", warnings=(), redactor=None):
        from google.adk.apps import App
        from google.adk.apps.app import EventsCompactionConfig
        from google.adk.runners import Runner
        from google.adk.sessions.sqlite_session_service import SqliteSessionService

        self.agent = agent
        self.config = config
        self.approve_mode = approve
        self.open_maps = open_maps
        self.console = console or render.make_console()
        self.input_fn = input_fn
        self.profile = profile
        self.app_name = app_name
        self.always: set = set()
        self.calls: list = []
        self.pending: list = []
        self._turn = None
        self.warnings = list(warnings)
        from .redact import secrets_redactor
        #: masks every known secret in what the chat prints (the log filter shares it)
        self.redactor = secrets_redactor(redactor)
        if db_path is None:
            from .agent import data_dir
            db_path = data_dir() / "sessions.db"
        self.sessions = SqliteSessionService(str(db_path))
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self._resumed = session_id is not None
        agent.before_tool_callback = self._before_tool
        agent.after_tool_callback = self._after_tool
        app = App(name=app_name, root_agent=agent,
                  events_compaction_config=EventsCompactionConfig(compaction_interval=20, overlap_size=2))
        self.runner = Runner(app=app, session_service=self.sessions)

    # -- approvals --------------------------------------------------------
    def _ask(self, prompt: str) -> str:
        if self.input_fn is not None:
            return self.input_fn(prompt)
        if not sys.stdin.isatty():
            return "n"
        return input(prompt)

    async def _ask_async(self, prompt: str) -> str:
        """The approval prompt, read on the event loop: a prompt in a worker
        thread would outlive a cancelled turn and take the next line typed."""
        if self.input_fn is not None:
            return self.input_fn(prompt)
        if not sys.stdin.isatty():
            return "n"
        from prompt_toolkit import PromptSession
        try:
            return await PromptSession().prompt_async(prompt)
        except (KeyboardInterrupt, EOFError):
            task = asyncio.current_task()
            if task is not None:
                task.cancel()  # Ctrl+C at the prompt cancels the turn
            raise asyncio.CancelledError from None

    _ALLOW = "Allow? [y]es / [n]o / [a]lways for this tool: "

    def _show_request(self, tool_name: str, args: dict) -> None:
        self.console.print(f"[yellow]{tool_name}[/yellow] wants to run:")
        if "code" in (args or {}):
            render.code_block(self.console, str(args["code"]))
        else:
            self.console.print(json.dumps(args, indent=2, default=str))

    def _answer(self, tool_name: str, answer: str) -> bool | None:
        """True or False for an answer, None to ask again."""
        answer = (answer or "").strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no", ""):
            return False
        if answer in ("a", "always"):
            self.always.add(tool_name)
            return True
        self.console.print("Answer y, n or a.")
        return None

    def _asks(self, tool_name: str, args: dict) -> bool:
        return _needs_approval(tool_name, args) and self.approve_mode != "auto" and tool_name not in self.always

    def approve(self, tool_name: str, args: dict) -> bool:
        """Whether ``tool_name`` may run with ``args``; asks when it must."""
        if not self._asks(tool_name, args):
            return True
        self._show_request(tool_name, args)
        while (verdict := self._answer(tool_name, self._ask(self._ALLOW))) is None:
            pass
        return verdict

    async def approve_async(self, tool_name: str, args: dict) -> bool:
        """:meth:`approve`, asking on the event loop."""
        if not self._asks(tool_name, args):
            return True
        self._show_request(tool_name, args)
        while (verdict := self._answer(tool_name, await self._ask_async(self._ALLOW))) is None:
            pass
        return verdict

    async def _before_tool(self, tool, args, tool_context):
        if await self.approve_async(tool.name, args):
            self.calls.append({"name": tool.name, "args": dict(args or {}), "result": None})
            self.console.print(render.tool_line(len(self.calls), tool.name, args))
            return None
        self.calls.append({"name": tool.name, "args": dict(args or {}), "result": "declined"})
        self.console.print(render.tool_line(len(self.calls), tool.name, args, "[red]declined[/red]"))
        return {"error": "The user declined this call. Do not retry it; say what it would have done."}

    async def _after_tool(self, tool, args, tool_context, tool_response):
        result = tool_response
        if hasattr(result, "model_dump"):
            result = result.model_dump(mode="json", exclude_none=True)
        for call in reversed(self.calls):
            if call["name"] == tool.name and call["result"] is None:
                call["result"] = result
                break
        failed = isinstance(result, dict) and (result.get("isError") or "error" in result)
        self.console.print(f"   [{'red' if failed else 'green'}]{'error' if failed else 'ok'}[/]"
                           f" [dim](/show {len(self.calls)})[/dim]")
        self._note_outputs(tool.name, args, result)
        return None

    def _note_outputs(self, name, args, result) -> None:
        """Print the paths of files a tool wrote; open maps with --open-maps."""
        for blob in _json_blobs(result):
            for key in ("path", "html_path", "file", "url"):
                v = blob.get(key)
                if isinstance(v, str) and (os.path.isabs(v) or v.startswith("http://localhost")
                                           or v.startswith("http://127.0.0.1")):
                    self.console.print(f"   [cyan]{key}[/cyan]: {v}")
                    if self.open_maps and name == "map_control" and v.endswith(".html"):
                        import webbrowser
                        webbrowser.open(pathlib.Path(v).as_uri() if os.path.isabs(v) else v)
            files = blob.get("files")
            if isinstance(files, list) and blob.get("folder"):
                for f in files:
                    self.console.print(f"   [cyan]file[/cyan]: {os.path.join(blob['folder'], str(f))}")

    # -- turns ------------------------------------------------------------
    async def _session(self):
        s = await self.sessions.get_session(app_name=self.app_name, user_id=USER_ID, session_id=self.session_id)
        if s is None:
            s = await self.sessions.create_session(app_name=self.app_name, user_id=USER_ID,
                                                   session_id=self.session_id)
        return s

    async def ask(self, text: str) -> str:
        """One turn: the model's answer (also printed). A cancelled turn
        returns "" and the chat goes on."""
        from google.genai import types
        await self._session()
        message = types.Content(role="user", parts=[types.Part(text=text)])
        answer = []
        try:
            async for event in self.runner.run_async(user_id=USER_ID, session_id=self.session_id,
                                                     new_message=message):
                if event.error_message:
                    self.console.print(f"[red]{event.error_code or 'error'}: "
                                       f"{self.redactor.redact(event.error_message)}[/red]")
                if event.author == "user" or event.partial or not event.content or not event.content.parts:
                    continue
                for part in event.content.parts:
                    if part.text and not getattr(part, "thought", False):
                        answer.append(part.text)
                        render.markdown(self.console, self.redactor.redact(part.text))
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and hasattr(current, "uncancel"):
                current.uncancel()
            self.console.print("[yellow](cancelled)[/yellow]")
            await self._answer_dangling_calls()
            return ""
        except Exception as exc:  # noqa: BLE001 - a model or tool failure ends the turn, not the chat
            self.console.print(f"[red]{type(exc).__name__}: {self.redactor.redact(exc)}[/red]")
            return ""
        return "\n".join(answer)

    async def _answer_dangling_calls(self) -> None:
        """A turn cancelled during a tool call leaves a call with no result,
        and the model would refuse the next turn: answer it as cancelled."""
        from google.adk.events import Event
        from google.genai import types
        s = await self._session()
        answered = {p.function_response.id for e in s.events if e.content and e.content.parts
                    for p in e.content.parts if p.function_response}
        open_calls = [(e, p.function_call) for e in s.events if e.content and e.content.parts
                      for p in e.content.parts if p.function_call and p.function_call.id not in answered]
        if not open_calls:
            return
        parts = [types.Part(function_response=types.FunctionResponse(
            id=fc.id, name=fc.name, response={"error": "cancelled by the user (Ctrl+C) before it finished"}))
            for _, fc in open_calls]
        await self.sessions.append_event(s, Event(author=self.agent.name, invocation_id=open_calls[-1][0].invocation_id,
                                                  content=types.Content(role="user", parts=parts)))
        for call in self.calls:
            if call["result"] is None:
                call["result"] = "cancelled"

    async def run(self) -> int:
        """The loop: read a line, run a turn or a command, until /exit."""
        for w in self.warnings:
            self.console.print(f"[yellow]{w}[/yellow]")
        self.console.print(f"[bold]{self.profile} chat[/bold], session {self.session_id}. "
                           "Type /help for commands, Ctrl+C to stop a turn, /exit to quit.")
        if self._resumed:
            await self._print_history()
        read = self._reader()
        previous = self._install_sigint()
        try:
            return await self._loop(read)
        finally:
            if previous is not None:
                signal.signal(signal.SIGINT, previous)

    def _install_sigint(self):
        """Ctrl+C cancels the running turn, every time. asyncio.run's own
        handler cancels only once, then ends the program."""
        if threading.current_thread() is not threading.main_thread():
            return None
        loop = asyncio.get_running_loop()

        def on_sigint(signum, frame):
            turn = self._turn
            if turn is not None and not turn.done():
                loop.call_soon_threadsafe(turn.cancel)
            else:
                raise KeyboardInterrupt

        try:
            return signal.signal(signal.SIGINT, on_sigint)
        except ValueError:
            return None

    async def _loop(self, read) -> int:
        interrupted = False
        while True:
            if self.pending:
                line = self.pending.pop(0)
            else:
                try:
                    line = await read()
                    interrupted = False
                except KeyboardInterrupt:
                    if interrupted:
                        return 0
                    interrupted = True
                    self.console.print("(Ctrl+C again, or /exit, to quit)")
                    continue
                except EOFError:
                    return 0
            line = (line or "").strip()
            if not line:
                continue
            if line.startswith("/"):
                if not self.handle_slash(line):
                    return 0
                continue
            turn = self._turn = asyncio.create_task(self.ask(line))
            try:
                await asyncio.shield(turn)
            except (KeyboardInterrupt, asyncio.CancelledError):
                turn.cancel()
                await turn
                current = asyncio.current_task()
                if current is not None and hasattr(current, "uncancel"):
                    while current.cancelling():
                        current.uncancel()

    def _reader(self):
        if self.input_fn is not None:
            async def read():
                return self.input_fn("> ")
            return read
        from prompt_toolkit import PromptSession
        from prompt_toolkit.history import FileHistory
        from .agent import data_dir
        session = PromptSession(history=FileHistory(str(data_dir() / "history.txt")))

        async def read():
            return await session.prompt_async("> ")
        return read

    async def _print_history(self) -> None:
        s = await self._session()
        for event in s.events:
            if not event.content or not event.content.parts:
                continue
            for part in event.content.parts:
                if part.text:
                    who = "you" if event.author == "user" else "model"
                    self.console.print(f"[dim]{who}:[/dim]")
                    render.markdown(self.console, part.text)

    # -- slash commands ---------------------------------------------------
    def handle_slash(self, line: str) -> bool:
        """Run a /command; False means quit."""
        name, _, arg = line[1:].strip().partition(" ")
        name, arg = name.lower(), arg.strip()
        if name in ("quit", "q"):
            name = "exit"
        if name not in SLASH:
            self.console.print(unknown("command", "/" + name, ["/" + n for n in SLASH]) + " Type /help for the list.")
            return True
        return SLASH[name][0](self, arg) is not False

    def _run_sync(self, coro):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            return pool.submit(asyncio.run, coro).result()

    def cmd_help(self, arg):
        if arg:
            key = arg.lstrip("/").lower()
            if key not in SLASH:
                self.console.print(unknown("command", "/" + key, ["/" + n for n in SLASH]))
                return
            self.console.print(f"[bold]/{key}[/bold]\n{SLASH[key][2]}")
            return
        for n, (_, short, _) in SLASH.items():
            self.console.print(f"  [bold]/{n}[/bold]  {short}")
        self.console.print("Type /help <command> for one in full. Anything else you type goes to the model.")

    def cmd_model(self, arg):
        from .agent import NotConfigured, resolve_model
        if not arg:
            m = self.agent.model
            self.console.print(f"Model: {m if isinstance(m, str) else getattr(m, 'model', type(m).__name__)}")
            return
        try:
            self.agent.model = resolve_model(self.config, arg)
        except NotConfigured as exc:
            self.console.print(f"[red]{exc}[/red]")
            return
        self.console.print(f"Model: {arg}")

    def cmd_login(self, arg):
        from . import login
        code = login.login(arg or None, prompt=self._ask)
        if code == 0:
            from .redact import secrets_redactor
            secrets_redactor(self.redactor)  # mask the new key from now on
        if code == 0 and (arg or "model") == "model":
            from . import config as _config
            self.config = _config.Config.load()
            self.cmd_model(self.config.get("model.provider") and
                           f"{self.config.get('model.provider')}/{self.config.get('model.name')}")

    def cmd_auth(self, arg):
        from . import login
        render.auth_table(self.console, login.auth_status(check=arg != "--no-check"))

    def _skills(self) -> dict:
        from georest import skills
        found = {n: s["description"] for n, s in skills.list_skills().items()}
        try:  # geeViz's skills, when geeViz is attached
            if self.profile == "geeviz":
                from geeViz import skills as gskills
                found.update({n: s.get("description", "") for n, s in gskills.list_skills().items()})
        except Exception:  # noqa: BLE001
            pass
        return found

    def cmd_skills(self, arg):
        for n, d in sorted(self._skills().items()):
            self.console.print(f"  [bold]{n}[/bold]  {d}")

    def cmd_skill(self, arg):
        found = self._skills()
        if arg not in found:
            self.console.print(unknown("skill", arg or "(none)", sorted(found)))
            return
        self.pending.append(f"Load the {arg} skill with load_skill and follow it for what I ask next. "
                            "Say in one line that it is loaded.")

    def cmd_tools(self, arg):
        from .agent import tool_names
        for server, names in tool_names(self.agent).items():
            self.console.print(f"[bold]{server}[/bold]: {', '.join(names)}")

    def cmd_map(self, arg):
        self.always.add("map_control")
        self.pending.append("Open the current map in my browser with map_control (action view), "
                            "and tell me its URL.")

    def cmd_outputs(self, arg):
        from georest.agentkit.outputs import output_dir
        d = output_dir()
        files = sorted(p for p in d.iterdir() if p.is_file()) if d.is_dir() else []
        if not files:
            self.console.print(f"No output files yet ({d}).")
        for p in files:
            self.console.print(f"  {p}  [dim]{p.stat().st_size} bytes[/dim]")

    def cmd_save(self, arg):
        from .agent import tool_names
        if not any("save_session" in names for names in tool_names(self.agent).values()):
            self.console.print("This chat runs no code (georest's tools are not code), so there is no script "
                               "to save. `geeviz chat` has run_code and saves it.")
            return
        where = f" to {arg}" if arg else ""
        self.pending.append(f"Save this session's code as a Python script{where} with save_session "
                            "(format py), and tell me the path.")

    def _session_list(self) -> list:
        resp = self._run_sync(self.sessions.list_sessions(app_name=self.app_name, user_id=USER_ID))
        return sorted(resp.sessions, key=lambda s: s.last_update_time or 0, reverse=True)

    def cmd_sessions(self, arg):
        import datetime
        for s in self._session_list():
            when = datetime.datetime.fromtimestamp(s.last_update_time).strftime("%Y-%m-%d %H:%M") \
                if s.last_update_time else ""
            mark = "  (this one)" if s.id == self.session_id else ""
            self.console.print(f"  {s.id}  {when}{mark}")

    def cmd_resume(self, arg):
        ids = [s.id for s in self._session_list()]
        if not arg:
            self.console.print("Which one? /sessions lists them.")
            return
        if arg not in ids:
            self.console.print(unknown("session", arg, ids))
            return
        self.session_id = arg
        self.calls = []
        self._run_sync(self._print_history())
        self.console.print(f"Resumed session {arg}.")

    def cmd_clear(self, arg):
        self.session_id = uuid.uuid4().hex[:12]
        self.calls = []
        self.always = set()
        self.console.print(f"New session {self.session_id}.")

    def cmd_show(self, arg):
        try:
            n = int(arg)
            call = self.calls[n - 1]
        except (ValueError, IndexError):
            self.console.print(f"Give a tool call number, 1 to {len(self.calls)}." if self.calls
                               else "No tool calls yet in this session.")
            return
        render.show_call(self.console, n, call)

    def cmd_exit(self, arg):
        return False


SLASH = {
    "help": (Chat.cmd_help, "the commands, or one in full",
             "/help lists the commands. /help <command> shows one in full."),
    "model": (Chat.cmd_model, "show or switch the chat model",
              "/model shows the chat model. /model <name> switches to it: a name (gemini-2.5-pro, "
              "claude-sonnet-4-5, gpt-5) or provider/name (anthropic/..., openai/..., ollama/llama3.1, "
              "vertex/gemini-2.5-pro). The provider must be signed in (/login model)."),
    "login": (Chat.cmd_login, "sign in to a model or a data service",
              "/login [target] signs in without leaving the chat. Targets: model (the default), google "
              "(Earth Engine and Google Cloud), esri (ArcGIS), earthdata (NASA), usgs, maps (Google Maps). "
              "Keys go to the system keychain; environment variables always win."),
    "auth": (Chat.cmd_auth, "what is signed in, and whether it works",
             "/auth shows each sign-in: set up or not, from where (environment, keychain, config), and "
             "whether the service accepts it. /auth --no-check skips asking the services."),
    "skills": (Chat.cmd_skills, "list the skills",
               "/skills lists the skills: tested workflows for one kind of request each."),
    "skill": (Chat.cmd_skill, "load a skill into the conversation",
              "/skill <name> asks the model to load that skill and follow it for your next request."),
    "tools": (Chat.cmd_tools, "the tools, by server",
              "/tools lists every tool the model can call, grouped by the MCP server it comes from."),
    "map": (Chat.cmd_map, "open the current map in the browser",
            "/map asks the model to open the map it has built in your browser (no approval prompt)."),
    "outputs": (Chat.cmd_outputs, "this session's output files",
                "/outputs lists the files the tools wrote (charts, tables, previews, maps) with their sizes."),
    "save": (Chat.cmd_save, "save the session's code as a script",
             "/save [path] asks for the session's code as a Python script (geeviz chat; georest's tools "
             "run no code)."),
    "sessions": (Chat.cmd_sessions, "past sessions",
                 "/sessions lists past sessions, newest first. /resume <id> reopens one."),
    "resume": (Chat.cmd_resume, "reopen a past session",
               "/resume <id> reopens a past session with its history; /sessions lists the ids."),
    "clear": (Chat.cmd_clear, "start a new session",
              "/clear starts a new, empty session (the old one stays in /sessions)."),
    "show": (Chat.cmd_show, "expand a tool call",
             "/show <n> shows tool call n in full: every argument (code highlighted) and the whole result."),
    "exit": (Chat.cmd_exit, "quit", "/exit (or /quit, or Ctrl+C twice at the prompt) ends the chat."),
}


def _json_blobs(obj):
    """Every dict in a tool result, including JSON inside MCP text blocks."""
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _json_blobs(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _json_blobs(v)
    elif isinstance(obj, str) and obj[:1] in "{[":
        try:
            yield from _json_blobs(json.loads(obj))
        except ValueError:
            return


def run_once(prompt: str, config, *, servers=None, model=None, approve: str = "ask", profile: str = "georest",
             console=None) -> int:
    """``-p``: one prompt, the answer printed, no questions. Tools that ask
    are declined unless ``approve="auto"``. Exit 0, 1 (failed) or 3 (no model)."""
    from . import agent as chat_agent
    if servers is None:
        servers = chat_agent.PROFILES[profile]["servers"]()
    try:
        agent, warnings = chat_agent.build_agent(config, servers, model=model, name=profile)
    except chat_agent.NotConfigured as exc:
        print(str(exc), file=sys.stderr)
        return 3
    for w in warnings:
        print(w, file=sys.stderr)
    chat = Chat(agent, config, approve=approve, console=console or render.make_console(stderr=False),
                input_fn=lambda _p: "n", profile=profile)
    answer = asyncio.run(chat.ask(prompt))
    return 0 if answer else 1
