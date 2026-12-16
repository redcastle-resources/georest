"""Baking COG tiles into a page with a size or time limit: photos as WebP,
everything whose colors carry values as exact PNG, as deep as the limit allows."""
import base64
import io
import json

import numpy as np
import pytest

pytest.importorskip("rio_tiler")
pytest.importorskip("rio_cogeo")
from rasterio.transform import from_origin  # noqa: E402

from georest.cog import write_cog  # noqa: E402
from georest.view import _bake, mapper  # noqa: E402

TRANSFORM = from_origin(-760000.0, 1990000.0, 30, 30)  # 5070, Colorado
RGB = {"bands": ["r", "g", "b"], "min": 0, "max": 255}


def photo(path, n=1024):
    """A picture: smooth color with noise, as an aerial photo compresses."""
    rng = np.random.default_rng(0)
    yy, xx = np.mgrid[0:n, 0:n] / n
    a = np.stack([120 + 80 * np.sin(6 * xx), 110 + 60 * yy, 90 + 50 * np.cos(5 * yy)])
    a = np.clip(a + rng.normal(0, 12, a.shape), 1, 255).astype("uint8")
    return write_cog(a, str(path), TRANSFORM, "EPSG:5070", band_names=["r", "g", "b"])


def classes(path, n=512):
    a = np.random.default_rng(1).integers(1, 3, (1, n, n)).astype("uint8")
    return write_cog(a, str(path), TRANSFORM, "EPSG:5070", band_names=["lc"], nodata=0,
                     classes={"lc": {1: ("Forest", "#228b22"), 2: ("Water", "#1f78b4")}})


def baked(m, **kw):
    doc = _bake.bake(m._doc, inline=True, **kw)
    return [layer["source"]["baked"] for layer in doc["layers"]], doc


def test_a_photo_is_baked_as_webp_and_looks_the_same(tmp_path):
    from PIL import Image
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    (b,), _ = baked(m, tile_budget=20)
    assert b["tiles"] and all(u.startswith("data:image/webp;base64,") for u in b["tiles"].values())
    from georest.view._cogroutes import REGISTRY
    entry = REGISTRY[m._doc["layers"][0]["source"]["id"]]
    key, uri = max(b["tiles"].items(), key=lambda kv: len(kv[1]))
    png = entry.source.tile(*map(int, key.split("/")), entry.plan)
    raw = base64.b64decode(uri.split(",", 1)[1])
    assert len(raw) < len(png) / 2
    a, w = (np.asarray(Image.open(io.BytesIO(x)).convert("RGBA")).astype(int) for x in (png, raw))
    assert np.array_equal(a[..., 3] > 0, w[..., 3] > 0)  # the same pixels are drawn
    seen = a[..., 3] > 0
    assert np.abs(a[seen][:, :3] - w[seen][:, :3]).mean() < 10


def test_class_colors_stay_exact(tmp_path):
    """Query and Chart area read an exported page's tile colors: a class
    color changed by lossy compression would read as no class."""
    from PIL import Image
    m = mapper()
    m.addLayer(classes(tmp_path / "c.tif"), {"autoViz": True}, "Classes")
    (b,), _ = baked(m, tile_budget=20)
    for uri in b["tiles"].values():
        assert uri.startswith("data:image/png;base64,")
        a = np.asarray(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("RGBA"))
        drawn = {tuple(int(v) for v in c) for c in a[a[..., 3] > 0][:, :3]}
        assert drawn <= {(0x22, 0x8B, 0x22), (0x1F, 0x78, 0xB4)}


def test_max_bytes_bakes_as_deep_as_fits_and_is_never_passed(tmp_path):
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    (whole,), _ = baked(m)
    full = sum(map(len, whole["tiles"].values()))
    limit = full // 2
    (b,), doc = baked(m, max_bytes=limit)
    assert 0 < sum(map(len, b["tiles"].values())) <= limit
    assert b["maxZoom"] < whole["maxZoom"]
    assert max(int(k.split("/")[0]) for k in b["tiles"]) == b["maxZoom"]  # no zoom left half there
    assert doc["cog"] == {"base": None}


def test_a_zoom_heavier_than_predicted_is_left_out_whole(tmp_path, monkeypatch):
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    real = _bake._Tiles.uris
    monkeypatch.setattr(_bake._Tiles, "uris",
                        lambda self, z, x, y: [u and u * (1 if z == self.zooms[0] else 50) for u in real(self, z, x, y)])
    (first,), _ = baked(m, tile_budget=1)
    size = sum(map(len, first["tiles"].values()))
    (b,), _ = baked(m, max_bytes=size * 8)
    assert b["tiles"].keys() == first["tiles"].keys() and b["maxZoom"] == first["maxZoom"]


def test_every_layer_gets_its_extent_before_any_goes_deeper(tmp_path):
    m = mapper()
    m.addLayer(photo(tmp_path / "a.tif"), dict(RGB), "Below")
    m.addLayer(photo(tmp_path / "b.tif"), dict(RGB), "Top")
    (below, top), _ = baked(m, max_seconds=0)  # no time for a second zoom
    assert below["tiles"] and top["tiles"]
    assert {k.split("/")[0] for k in below["tiles"]} == {str(below["maxZoom"])}


def test_a_layer_that_cannot_fit_at_all_says_so(tmp_path):
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    with pytest.raises(ValueError, match="Photo.*smaller area"):
        baked(m, max_bytes=100)


def test_without_max_bytes_an_inline_page_is_still_refused_past_its_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(_bake, "INLINE_MAX_BYTES", 1000)
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    with pytest.raises(ValueError, match="inline page would pass"):
        baked(m)


def test_a_folder_bake_keeps_png_files(tmp_path):
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    doc = _bake.bake(m._doc, str(tmp_path / "map.html"), tile_budget=20)
    url = doc["layers"][0]["source"]["baked"]["url"]
    assert url == "map_tiles/layer-1/0/{z}/{x}/{y}.png"
    files = list((tmp_path / "map_tiles").rglob("*.png"))
    assert files and all(f.read_bytes()[:4] == b"\x89PNG" for f in files)
    json.dumps(doc)
