"""The agent loop georest's MCP server shares with geeViz's."""
import asyncio
import json

import pytest

server = pytest.importorskip("georest.mcp.server")
from georest.cog import make_test_cogs  # noqa: E402


def call(tool_name, **args):
    out = asyncio.run(server.mcp.call_tool(tool_name, args))
    blocks = out[0] if isinstance(out, tuple) else out
    return json.loads(blocks[0].text)


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "LOCAL", True)
    monkeypatch.setenv("GEOREST_OUTPUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(server, "_MAP", None)
    return tmp_path


@pytest.fixture(scope="module")
def cog(tmp_path_factory):
    return make_test_cogs(str(tmp_path_factory.mktemp("cogs")), plain=False)["landcover"]["2023"]


def test_common_tool_names():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert {"search_datasets", "inspect_asset", "search_codebase", "map_control", "view_output",
            "env_info", "load_skill"} <= names


def test_inspect_local_needs_local(cog, monkeypatch):
    monkeypatch.setattr(server, "LOCAL", False)
    assert "error" in call("inspect_asset", asset_id=cog)


def test_inspect_local_with_local(cog, local):
    assert call("inspect_asset", asset_id=cog)["kind"] == "cog"


def test_search_codebase_name():
    out = call("search_codebase", name="open_cog")
    assert "open_cog(" in out["results"][0]["signature"]


def test_load_skill_did_you_mean():
    out = call("load_skill", name="wether")
    assert "error" in out and out["did_you_mean"][0] == "weather"


def test_env_info_credentials_no_values(monkeypatch):
    monkeypatch.setenv("EARTHDATA_TOKEN", "sekrit-value-1")
    out = call("env_info", action="credentials")
    assert out["earthdata"]["configured"]
    assert "sekrit-value-1" not in json.dumps(out)


def test_search_datasets_bad_source():
    out = call("search_datasets", query="lidar", source="stak")
    assert "error" in out and out["did_you_mean"] == ["stac"]


def test_map_control_add_check_export(cog, local):
    assert call("map_control", action="add", source=cog, name="lc")["added"] == "lc"
    assert call("map_control", action="check")["layers"][0]["status"] == "pass"
    out = call("map_control", action="export", filename="m.html")
    assert out["path"].endswith("m.html")


def test_map_control_export_needs_local(cog, monkeypatch):
    monkeypatch.setattr(server, "LOCAL", False)
    monkeypatch.setattr(server, "_MAP", None)
    assert "error" in call("map_control", action="export")


def test_map_control_unknown_action():
    out = call("map_control", action="chek")
    assert out["did_you_mean"] == ["check"]


def test_view_output_table(local):
    out_dir = local / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "t.csv").write_text("a\n1\n2\n")
    out = call("view_output", filename="t.csv")
    assert out["type"] == "table" and len(out["rows"]) == 2
