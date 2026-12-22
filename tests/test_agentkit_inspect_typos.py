"""A mistyped STAC catalog or collection gets an error naming real ones (review: Important 4)."""
import pandas as pd
import pytest

from georest.agentkit import inspect as gi
from georest.cloud import stac


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(gi, "_catalog_names", lambda: ["earth-search", "planetary-computer"])
    monkeypatch.setattr(stac, "collections", lambda catalog, *a, **k: pd.DataFrame(
        {"id": ["sentinel-2-l2a", "sentinel-1-grd", "landsat-c2-l2"]}))
    monkeypatch.setattr(stac, "assets", lambda *a, **k: pytest.fail("a typo reached the catalog"))


def test_typo_collection_without_item_is_an_error_with_matches():
    out = gi.inspect_reference("earth-search/sentinel-2-l2aa")
    assert "error" in out and "sentinel-2-l2aa" in out["error"]
    assert out["did_you_mean"][0] == "sentinel-2-l2a"


def test_typo_collection_with_item_suggests_collections_not_the_catalog():
    out = gi.inspect_reference("earth-search/sentinel-2-l2aa/S2A_X")
    assert out["did_you_mean"][0] == "sentinel-2-l2a"


def test_typo_catalog_names_the_catalog_not_local_paths():
    out = gi.inspect_reference("earth-serch/sentinel-2-l2a")
    assert "earth-serch" in out["error"] and "local" not in out["error"]
    assert out["did_you_mean"][0] == "earth-search"


def test_real_collection_without_item_still_answers():
    out = gi.inspect_reference("earth-search/sentinel-2-l2a")
    assert out["kind"] == "stac" and "error" not in out
