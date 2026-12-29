"""A search row for a dataset that carries its own STAC catalog is inspected
through that catalog, not by opening the dataset's folder URL as a file.

The geeViz agent passed this Source Cooperative row (from search_datasets)
to inspect_asset and got "Cannot tell what '.../treemap/' is".
"""
import pandas as pd
import pytest

from georest.agentkit import inspect as gi
from georest.cloud import stac

CAT = "https://data.source.coop/redcastle-resources/treemap/catalog.json"
ROW = {"source": "georest:dataset with a STAC catalog", "title": "TreeMap",
       "kind": "dataset with a STAC catalog",
       "url": "https://data.source.coop/redcastle-resources/treemap/",
       "catalog": CAT, "id": "redcastle-resources/treemap",
       "reader": "georest.cloud.stac.search", "georest_source": "sourcecoop"}


@pytest.fixture
def offline(monkeypatch):
    calls = {}
    monkeypatch.setattr(stac, "collections", lambda catalog, *a, **k: calls.setdefault("cols", catalog) and pd.DataFrame(
        {"id": ["treemap"], "title": ["TreeMap"], "summary": ["TreeMap 30-meter forest attribute rasters"],
         "start": ["2023-01-01T00:00:00Z"], "end": ["2023-12-31T23:59:59Z"]}))
    monkeypatch.setattr(stac, "search", lambda catalog, collections, **k: pd.DataFrame(
        {"catalog": [catalog], "collection": ["treemap"], "id": ["TreeMap2023"], "datetime": ["2023-01-01"]}))
    monkeypatch.setattr(stac, "assets", lambda catalog, collection, item: pd.DataFrame(
        {"key": ["data", "rat_csv"], "title": ["TreeMap 2023", "RAT"],
         "type": ["image/tiff; application=geotiff; profile=cloud-optimized", "text/csv"],
         "roles": [["data"], ["metadata"]], "access": ["open", "open"]}))
    monkeypatch.setattr(gi, "_raster", lambda info, ref, label: {"bands": ["b1"]})
    import georest.cloud as gc
    monkeypatch.setattr(gc, "open_asset", lambda scene, key: type("A", (), {"describe": lambda s: {}})())
    return calls


def test_the_row_is_read_through_its_catalog(offline):
    out = gi.inspect_reference(ROW)
    assert "error" not in out, out
    assert out["kind"] == "stac" and out["catalog"] == CAT
    assert offline["cols"] == CAT
    assert [c["id"] for c in out["collections"]] == ["treemap"]


def test_a_one_collection_catalog_shows_its_first_item_files(offline):
    out = gi.inspect_reference(ROW)
    assert out["collection"] == "treemap" and out["item"] == "TreeMap2023"
    assert [a["key"] for a in out["assets"]] == ["data", "rat_csv"]
    assert out["first_raster_asset"] == "data"


def test_the_row_as_json_text_works_too(offline):
    import json
    assert gi.inspect_reference(json.dumps(ROW))["catalog"] == CAT


def test_how_to_use_names_the_catalog_search(offline):
    out = gi.inspect_reference(ROW)
    assert CAT in out["how_to_use"]["python"]


def test_an_unreachable_catalog_says_so_and_names_it(monkeypatch):
    def boom(*a, **k):
        raise OSError("connection reset")
    monkeypatch.setattr(stac, "collections", boom)
    out = gi.inspect_reference(ROW)
    assert "error" in out and "connection reset" in out["error"]
    assert "Cannot tell what" not in out["error"]
