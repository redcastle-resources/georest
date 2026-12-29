"""One gate for every reference a hosted server is handed (review: Critical 1-2, Important 1)."""
import json

import pytest

from georest.agentkit import inspect as gi


@pytest.mark.parametrize("ref", [
    "C:/data/landcover.tif",
    "/vsizip/C:/x.zip/a.tif",
    "/vsicurl/http://169.254.169.254/a.tif",
    "http://169.254.169.254/a.tif",
    "gs://private-bucket/a.tif",
    "s3://private-bucket/a.tif",
    {"url": "C:/data/landcover.tif"},
    {"data_url": "http://127.0.0.1/a.parquet"},
    {"catalog": "http://127.0.0.1:9/", "collection": "c", "id": "i"},
    {"type": "Feature", "assets": {"data": {"href": "file:///etc/passwd"}}},
    json.dumps({"url": "C:/data/landcover.tif"}),
])
def test_a_hosted_server_refuses_what_is_not_public_https(ref):
    with pytest.raises(ValueError):
        gi.gate_ref(ref, allow_local=False)


def test_a_local_server_takes_local_files_and_buckets():
    for ref in ("C:/data/landcover.tif", {"url": "C:/x.tif"}, "gs://b/a.tif", "/vsizip/C:/x.zip/a.tif"):
        gi.gate_ref(ref, allow_local=True)


def test_a_named_catalog_row_passes_without_a_lookup():
    gi.gate_ref({"catalog": "earth-search", "collection": "sentinel-2-l2a", "id": "x"}, allow_local=False)


def test_inspect_reference_refuses_an_internal_stac_catalog_without_calling_it(monkeypatch):
    from georest.cloud import stac
    monkeypatch.setattr(stac, "assets", lambda *a, **k: pytest.fail("the catalog was called"))
    out = gi.inspect_reference({"catalog": "http://127.0.0.1:9/", "collection": "c", "id": "i"}, allow_local=False)
    assert "error" in out and "public" in out["error"]


def test_hosted_map_control_add_refuses_a_local_file_in_a_json_row(monkeypatch, tmp_path):
    from georest.mcp import server
    monkeypatch.setattr(server, "LOCAL", False)
    monkeypatch.setattr(server, "_MAP", None, raising=False)
    tif = tmp_path / "a.tif"
    tif.write_bytes(b"x")
    out = json.loads(server._safe(server.map_control)("add", source=json.dumps({"url": str(tif)})))
    assert "error" in out and "local" in out["error"]
