import json

import pytest

from georest.agentkit.inspect import inspect_reference
from georest.cog import make_test_cogs


@pytest.fixture(scope="module")
def cogs(tmp_path_factory):
    return make_test_cogs(str(tmp_path_factory.mktemp("cogs")), plain=False)


def test_inspect_local_cog_classes(cogs):
    path = cogs["landcover"]["2023"]
    out = inspect_reference(path, allow_local=True)
    assert out["kind"] == "cog"
    assert [b["name"] for b in out["bands"]] == ["landcover"]
    assert out["bands"][0]["classes"], out
    assert len(out["extent_4326"]) == 4
    assert out["how_to_use"]["map_control"]["action"] == "add"
    json.dumps(out)


def test_inspect_local_geojson_fields(tmp_path):
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": n, "n": i},
         "geometry": {"type": "Point", "coordinates": [-105 + i, 40]}}
        for i, n in enumerate(["a", "b", "c"])]}
    p = tmp_path / "pts.geojson"
    p.write_text(json.dumps(gj))
    out = inspect_reference(str(p), allow_local=True)
    assert out["kind"] == "vector"
    assert set(out["fields"]) >= {"name", "n"}
    assert out["feature_count"] == 3


def test_inspect_local_refused_without_allow_local(cogs):
    out = inspect_reference(cogs["landcover"]["2023"])
    assert "error" in out
    assert "local" in out["error"]


def test_inspect_unknown_string_suggests():
    out = inspect_reference("not-a-thing")
    assert "error" in out
    assert out["accepts"]


def test_inspect_private_url_refused():
    out = inspect_reference("https://127.0.0.1/x.tif")
    assert "error" in out
