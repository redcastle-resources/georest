"""lcms_summary accepts short Forest Service names (moved from geeViz's MCP).

The LCMS API knows a unit only by its full name ("Tonto National Forest",
"Cave Creek Ranger District") and answers anything else with "Invalid
Summary Area". Asked for a ranger district's land use change, an agent sent
district="Cave Creek", got that error, and rebuilt the numbers from raw
rasters, which disagreed with the official summaries. Hermetic: the API call
is a fake that knows only full names.
"""
import asyncio
import json

import pandas as pd
import pytest

server = pytest.importorskip("georest.mcp.server")

FULL = {("Tonto National Forest", "Cave Creek Ranger District"), ("Tonto National Forest", "")}


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(product, *, state="", county="", region="", forest="", district="", year=None,
             startyear=None, endyear=None):
        seen.append((forest, district))
        if (forest, district) not in FULL:
            raise RuntimeError(f"Invalid Summary Area (sent: forest={forest!r}, district={district!r})")
        return pd.DataFrame([{"year": 1985 + i % 41, "class_name": f"c{i}", "acres": float(i)} for i in range(459)])

    monkeypatch.setattr(server.lcms, "lcms_summary", fake)
    return seen


def call(**args):
    out = asyncio.run(server.mcp.call_tool("lcms_summary", args))
    blocks = out[0] if isinstance(out, tuple) else out
    return json.loads(blocks[0].text)


def test_short_district_and_forest_resolve(calls):
    out = call(product="Land_Use", forest="Tonto", district="Cave Creek")
    assert "error" not in out, out
    assert out["forest"] == "Tonto National Forest" and out["district"] == "Cave Creek Ranger District"
    assert calls[0] == ("Tonto", "Cave Creek"), "the names as given are tried first"
    assert len(out["rows"]) == 459


def test_short_forest_alone(calls):
    assert call(product="Change", forest="Tonto")["forest"] == "Tonto National Forest"


def test_full_names_take_one_call(calls):
    call(forest="Tonto National Forest", district="Cave Creek Ranger District")
    assert len(calls) == 1


def test_unknown_name_still_errors(calls):
    assert "Invalid Summary Area" in call(forest="Nowhere", district="Nothing")["error"]
