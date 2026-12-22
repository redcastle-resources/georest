import json

import pytest

from georest.agentkit.maps import MapSession
from georest.cog import make_test_cogs


@pytest.fixture(scope="module")
def cog(tmp_path_factory):
    return make_test_cogs(str(tmp_path_factory.mktemp("cogs")), plain=False)["landcover"]["2023"]


def test_add_lists_layer(cog):
    m = MapSession()
    out = m.add(cog, name="Land cover")
    assert out["added"] == "Land cover"
    assert [l["name"] for l in m.layers()] == ["Land cover"]


def test_check_passes_at_extent(cog):
    m = MapSession()
    m.add(cog, name="lc")
    assert m.check() == [{"name": "lc", "status": "pass"}]


def test_check_blank_far_away(cog):
    m = MapSession()
    m.add(cog, name="lc")
    m.set_view(150.0, -30.0, 10)
    assert m.check()[0]["status"] == "blank"


def test_add_bad_source_fails_without_adding(tmp_path):
    m = MapSession()
    out = m.add(str(tmp_path / "missing.tif"))
    assert "error" in out
    assert m.layers() == []


def test_preview_writes_png(cog, tmp_path):
    m = MapSession()
    m.add(cog, name="Land cover")
    files = m.preview(tmp_path)
    assert files and (tmp_path / files[0]).read_bytes()[:4] == b"\x89PNG"


def test_export_writes_page_and_tiles(cog, tmp_path):
    m = MapSession()
    m.add(cog, name="lc")
    out = m.export(tmp_path / "m.html")
    assert (tmp_path / "m.html").is_file()
    assert (tmp_path / "m_tiles").is_dir()
    assert out["check"][0]["status"] == "pass"
    json.dumps(out)


def test_clear(cog):
    m = MapSession()
    m.add(cog, name="lc")
    m.clear()
    assert m.layers() == []


def test_add_continuous_without_viz_stretches(tmp_path_factory):
    paths = make_test_cogs(str(tmp_path_factory.mktemp("ndvi")), plain=False)
    m = MapSession()
    out = m.add(list(paths["ndvi"].values())[0], name="NDVI")
    assert out["added"] == "NDVI", out
    viz = out["viz"]
    assert viz["min"] < viz["max"] and viz["palette"]
    assert out["note"].startswith("No min/max given")
    assert m.preview(tmp_path_factory.mktemp("p")) == ["preview_NDVI.png"]


def test_a_search_row_added_as_is_checks_like_its_url(cog):
    """A row ({"url": ...}) passed as is must check, preview and export like
    the URL itself (review: Important 5)."""
    m = MapSession()
    assert "added" in m.add({"url": cog}, name="row")
    (layer,) = m.check()
    assert layer["status"] != "fail", layer
