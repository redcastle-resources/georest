import io
import re

import pytest

pytest.importorskip("google.adk")

from georest.chat import cli, config  # noqa: E402
from georest.chat import help as chat_help  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("GEOREST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "config_path", lambda: tmp_path / "config.toml")
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
                "GOOGLE_GENAI_USE_VERTEXAI", "OLLAMA_API_BASE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(config, "get_secret", lambda name: (None, None))
    monkeypatch.setattr("sys.stdin", io.StringIO(""))


def test_unknown_subcommand_suggests(capsys):
    assert cli.main(["chta"]) == 2
    assert 'Did you mean "chat"?' in capsys.readouterr().err


def test_unknown_flag_suggests(capsys):
    assert cli.main(["chat", "--modle", "x"]) == 2
    assert '"--model"' in capsys.readouterr().err


def test_bad_choice_suggests(capsys):
    assert cli.main(["chat", "--approve", "auot"]) == 2
    assert '"auto"' in capsys.readouterr().err


@pytest.mark.parametrize("command", list(chat_help.HELP))
def test_help_lists_every_flag(command, capsys):
    argv = ["--help"] if command == "georest" else [command, "--help"]
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    parser = cli.build_parser("georest")
    sub = parser if command == "georest" else cli.subparser(parser, command)
    for action in sub._actions:
        for opt in action.option_strings:
            assert opt in out, f"{command} --help misses {opt}"
    assert "Exit codes" in out and "Examples" in out


def test_help_command_matches_dash_help(capsys):
    cli.main(["help", "login"])
    a = capsys.readouterr().out
    cli.main(["login", "--help"])
    assert a == capsys.readouterr().out


def test_help_unknown_topic(capsys):
    assert cli.main(["help", "logn"]) == 2
    assert '"login"' in capsys.readouterr().err


def test_prompt_without_model_exits_3(capsys):
    assert cli.main(["chat", "-p", "hi"]) == 3
    assert "GEMINI_API_KEY" in capsys.readouterr().err


def test_login_unknown_target_exits_2(capsys):
    assert cli.main(["login", "modl"]) == 2
    assert '"model"' in capsys.readouterr().out + capsys.readouterr().err


def test_auth_status_json(capsys):
    assert cli.main(["auth", "--json", "--no-check"]) == 0
    out = capsys.readouterr().out
    assert re.search(r'"target": "model"', out)
