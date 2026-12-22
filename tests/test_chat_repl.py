import asyncio
import io

import pytest

pytest.importorskip("google.adk")
pytest.importorskip("aiosqlite")

from google.adk.agents import LlmAgent  # noqa: E402

from georest.chat import config, repl, render  # noqa: E402
from tests.test_chat_fakes import ScriptedLlm  # noqa: E402

RAN = []


def run_code(code: str) -> dict:
    """Run Python (a stand-in for geeViz's run_code)."""
    RAN.append(code)
    return {"stdout": "ran"}


def make_chat(tmp_path, script, answers=(), approve="ask", db="s.db", session_id=None):
    llm = ScriptedLlm(script=list(script), seen=[])
    agent = LlmAgent(name="georest", model=llm, instruction=lambda _c: "test", tools=[run_code])
    out = io.StringIO()
    console = render.make_console(file=out, width=120)
    it = iter(answers)
    chat = repl.Chat(agent, config.Config(tmp_path / "c.toml"), approve=approve, console=console,
                     input_fn=lambda prompt: next(it), db_path=tmp_path / db, session_id=session_id)
    return chat, llm, out


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    RAN.clear()
    monkeypatch.setenv("GEOREST_DATA_DIR", str(tmp_path))


def test_ask_returns_the_answer(tmp_path):
    chat, _, out = make_chat(tmp_path, ["Hello from the **model**"])
    assert asyncio.run(chat.ask("hi")) == "Hello from the **model**"
    assert "Hello from the model" in out.getvalue()


def test_unknown_slash_suggests(tmp_path):
    chat, _, out = make_chat(tmp_path, [])
    assert chat.handle_slash("/hlep") is True
    assert 'Did you mean "/help"' in out.getvalue()


def test_help_lists_every_command_and_one_in_full(tmp_path):
    chat, _, out = make_chat(tmp_path, [])
    chat.handle_slash("/help")
    for name in repl.SLASH:
        assert f"/{name}" in out.getvalue()
    chat.handle_slash("/help resume")
    assert repl.SLASH["resume"][2] in out.getvalue()


def test_exit(tmp_path):
    chat, _, _ = make_chat(tmp_path, [])
    assert chat.handle_slash("/exit") is False


def test_declined_run_code_does_not_run(tmp_path):
    chat, llm, out = make_chat(tmp_path, [{"call": "run_code", "args": {"code": "print(1)"}}, "ok, skipped"],
                               answers=["n"])
    assert asyncio.run(chat.ask("run it")) == "ok, skipped"
    assert RAN == []
    assert "declined" in str(llm.seen[-1].contents[-1])
    assert "print(1)" in out.getvalue()


def test_always_approves_later_calls(tmp_path):
    script = [{"call": "run_code", "args": {"code": "a=1"}}, "one",
              {"call": "run_code", "args": {"code": "b=2"}}, "two"]
    chat, _, _ = make_chat(tmp_path, script, answers=["a"])
    asyncio.run(chat.ask("first"))
    asyncio.run(chat.ask("second"))  # no second answer: next(it) would raise
    assert RAN == ["a=1", "b=2"]


def test_auto_approve_never_asks(tmp_path):
    chat, _, _ = make_chat(tmp_path, [{"call": "run_code", "args": {"code": "c=3"}}, "done"], approve="auto")
    asyncio.run(chat.ask("go"))
    assert RAN == ["c=3"]


def test_cancel_keeps_the_chat_usable(tmp_path):
    class Slow(ScriptedLlm):
        async def generate_content_async(self, llm_request, stream=False):
            if not self.seen:
                self.seen.append(llm_request)
                await asyncio.sleep(30)
            async for r in super().generate_content_async(llm_request, stream):
                yield r

    chat, _, _ = make_chat(tmp_path, [])
    chat.agent.model = Slow(script=["after"], seen=[])

    async def scenario():
        turn = asyncio.create_task(chat.ask("slow"))
        await asyncio.sleep(0.5)
        turn.cancel()
        first = await turn
        second = await chat.ask("again")
        return first, second

    first, second = asyncio.run(scenario())
    assert first == "" and second == "after"


def test_resume_reloads_history(tmp_path):
    chat, _, _ = make_chat(tmp_path, ["hi"])
    asyncio.run(chat.ask("remember the word heron"))
    sid = chat.session_id
    chat2, llm2, _ = make_chat(tmp_path, ["yes"], session_id=sid)
    asyncio.run(chat2.ask("what word?"))
    assert "heron" in str(llm2.seen[-1].contents)


def test_sessions_and_resume_suggest(tmp_path):
    chat, _, out = make_chat(tmp_path, ["hi"])
    asyncio.run(chat.ask("hello"))
    chat.handle_slash("/sessions")
    assert chat.session_id in out.getvalue()
    chat.handle_slash("/resume nope")
    assert "unknown session" in out.getvalue()


def test_show_expands_a_call(tmp_path):
    chat, _, out = make_chat(tmp_path, [{"call": "run_code", "args": {"code": "x = 42"}}, "done"], approve="auto")
    asyncio.run(chat.ask("go"))
    chat.handle_slash("/show 1")
    assert "x = 42" in out.getvalue() and "ran" in out.getvalue()


def test_run_once_without_model_exits_3(tmp_path, monkeypatch, capsys):
    from georest.chat import agent as chat_agent

    def nope(*a, **k):
        raise chat_agent.NotConfigured("set GEMINI_API_KEY")
    monkeypatch.setattr(chat_agent, "build_agent", nope)
    assert repl.run_once("hi", config.Config(tmp_path / "c.toml"), servers=[]) == 3
    assert "GEMINI_API_KEY" in capsys.readouterr().err


async def slow_tool(seconds: int) -> dict:
    """Wait (a stand-in for a long export)."""
    await asyncio.sleep(seconds)
    return {"waited": seconds}


def test_cancel_during_a_tool_answers_the_call(tmp_path):
    chat, llm, _ = make_chat(tmp_path, [{"call": "slow_tool", "args": {"seconds": 30}}, "next answer"])
    chat.agent.tools.append(slow_tool)

    async def scenario():
        turn = asyncio.create_task(chat.ask("wait"))
        await asyncio.sleep(1.0)
        turn.cancel()
        await turn
        return await chat.ask("go on")

    assert asyncio.run(scenario()) == "next answer"
    contents = llm.seen[-1].contents
    calls = [p.function_call.id for c in contents for p in c.parts if p.function_call]
    responses = [p.function_response.id for c in contents for p in c.parts if p.function_response]
    assert calls and set(calls) <= set(responses)


def test_every_ctrl_c_cancels_its_turn_and_the_chat_goes_on(tmp_path):
    """asyncio.run raises KeyboardInterrupt from the second SIGINT on: the
    chat must cancel each turn, however many (review: Important 2)."""
    import signal

    chat, _, _ = make_chat(tmp_path, [], answers=["q1", "q2", "q3", "/exit"])
    cancelled = []

    async def slow(text):
        asyncio.get_running_loop().call_later(0.05, signal.raise_signal, signal.SIGINT)
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            asyncio.current_task().uncancel()
            cancelled.append(text)
        return ""

    chat.ask = slow
    assert asyncio.run(chat.run()) == 0
    assert cancelled == ["q1", "q2", "q3"]
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_approval_is_asked_on_the_event_loop_not_in_a_thread(tmp_path):
    """An approval prompt in a worker thread outlives a cancelled turn and
    steals the next line typed (review: Important 3)."""
    import threading

    chat, _, _ = make_chat(tmp_path, [])
    threads = []

    def answer(prompt):
        threads.append(threading.current_thread() is threading.main_thread())
        return "y"

    chat.input_fn = answer

    class Tool:
        name = "run_code"

    assert asyncio.run(chat._before_tool(Tool(), {"code": "1"}, None)) is None
    assert threads == [True]


def _failing_runner(chat, message):
    async def run_async(**kw):
        raise RuntimeError(message)
        yield  # an async generator

    chat.runner.run_async = run_async


def test_an_error_that_echoes_a_key_is_printed_masked(tmp_path, monkeypatch):
    """Errors print to the terminal: they go through the redactor too (review: Important 9)."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-0123456789")
    chat, _, out = make_chat(tmp_path, [])
    _failing_runner(chat, "401 invalid x-api-key sk-ant-test-0123456789")
    asyncio.run(chat.ask("hi"))
    assert "sk-ant-test-0123456789" not in out.getvalue()
    assert "****" in out.getvalue()


def test_a_key_signed_in_mid_chat_is_masked_after(tmp_path, monkeypatch):
    from georest.chat import login

    def fake_login(target, prompt=None, **kw):
        monkeypatch.setenv("EARTHDATA_TOKEN", "edl-token-abcdef123456")
        return 0

    monkeypatch.setattr(login, "login", fake_login)
    chat, _, out = make_chat(tmp_path, [])
    chat.cmd_login("earthdata")
    _failing_runner(chat, "refused edl-token-abcdef123456")
    asyncio.run(chat.ask("hi"))
    assert "edl-token-abcdef123456" not in out.getvalue()
