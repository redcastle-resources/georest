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
        a = np.asarray(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("RGBA"))
        drawn = {tuple(int(v) for v in c) for c in a[a[..., 3] > 0][:, :3]}
        assert drawn <= {(0x22, 0x8B, 0x22), (0x1F, 0x78, 0xB4)}


def test_a_ramp_keeps_every_pixel_in_fewer_bytes(tmp_path):
    from PIL import Image

    from georest.view._cogroutes import REGISTRY
    m = mapper()
    m.addLayer(world(tmp_path / "w.tif"), {"min": 0, "max": 40}, "Temperature")
    (b,), _ = baked(m, tile_budget=20)
    entry = REGISTRY[m._doc["layers"][0]["source"]["id"]]
    kept = read = 0
    for key, uri in b["tiles"].items():
        png, raw = entry.source.tile(*map(int, key.split("/")), entry.plan), base64.b64decode(uri.split(",", 1)[1])
        a, w = (np.asarray(Image.open(io.BytesIO(x)).convert("RGBA")) for x in (png, raw))
        assert np.array_equal(a[..., 3], w[..., 3]) and np.array_equal(a[a[..., 3] > 0], w[w[..., 3] > 0])
        kept, read = kept + len(raw), read + len(png)
    assert kept < 0.8 * read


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
                        lambda self, z, x, y, *a: [u and u * (1 if z == self.steps[0][0] else 50) for u in real(self, z, x, y, *a)])
    (first,), _ = baked(m, tile_budget=1)
    size = sum(map(len, first["tiles"].values()))
    (b,), _ = baked(m, max_bytes=size * 8)
    assert b["maxZoom"] == first["maxZoom"]
    assert {k for k in b["tiles"] if k.startswith(f"{b['maxZoom']}/")} == first["tiles"].keys()


def test_every_layer_gets_its_extent_before_any_goes_deeper(tmp_path):
    m = mapper()
    m.addLayer(photo(tmp_path / "a.tif"), dict(RGB), "Below")
    m.addLayer(photo(tmp_path / "b.tif"), dict(RGB), "Top")
    (below, top), _ = baked(m, max_seconds=0)  # no time for a second zoom
    assert below["tiles"] and top["tiles"]
    assert max(int(k.split("/")[0]) for k in below["tiles"]) == below["maxZoom"] == top["maxZoom"]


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


def bounds_of(m):
    return m._doc["layers"][0]["source"]["bounds"]


def at(lon, lat, half):
    return [lon - half, lat - half, lon + half, lat + half]


def zoom_of(key):
    return int(key.split("/")[0])


def test_a_layer_much_larger_than_the_view_is_baked_deep_around_it(tmp_path):
    """A national raster opened on a city came out sharp to zoom 5, at the
    cost of the whole country's tiles."""
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif", 4096), dict(RGB), "Photo")
    w, s, e, n = bounds_of(m)
    view = at((w + e) / 2, (s + n) / 2, 0.03)
    (all_of_it,), _ = baked(m, max_bytes=400_000)
    (b,), doc = baked(m, max_bytes=400_000, view=view)
    assert b["maxZoom"] > all_of_it["maxZoom"]
    assert sum(map(len, b["tiles"].values())) <= 400_000
    whole = [z for z, held in b["zooms"].items() if held is None]
    assert whole and max(whole) < b["maxZoom"]
    for z, held in b["zooms"].items():
        if held:  # every tile over the view is in the page, and no tile outside what it says it holds
            assert all(held[0] <= x <= held[2] and held[1] <= y <= held[3] for x, y in _bake.tiles_covering(view, z))
            assert {tuple(map(int, k.split("/")[1:])) for k in b["tiles"] if zoom_of(k) == z} <= {
                (x, y) for x in range(held[0], held[2] + 1) for y in range(held[1], held[3] + 1)}
    json.dumps(doc)


@pytest.mark.parametrize("where", ["all of it", "elsewhere"])
def test_a_view_of_the_whole_layer_or_of_none_of_it_changes_nothing(tmp_path, where):
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif"), dict(RGB), "Photo")
    view = bounds_of(m) if where == "all of it" else at(10, 10, 0.1)
    (b,), _ = baked(m, tile_budget=60, view=view)
    (plain,), _ = baked(m, tile_budget=60)
    assert b == plain and "zooms" not in b


def test_all_of_a_slow_layer_is_left_out_before_the_view_is(tmp_path, monkeypatch):
    import time
    m = mapper()
    m.addLayer(photo(tmp_path / "p.tif", 4096), dict(RGB), "Photo")
    w, s, e, n = bounds_of(m)
    first = _bake.extent_zoom(bounds_of(m))
    real = _bake._Tiles.uris

    def slow(self, z, x, y, *a):
        if z == first:
            time.sleep(0.4)
        return real(self, z, x, y, *a)
    monkeypatch.setattr(_bake._Tiles, "uris", slow)
    (b,), _ = baked(m, max_seconds=0.5, max_bytes=10**7, view=at((w + e) / 2, (s + n) / 2, 0.02))
    assert b["tiles"] and None not in b["zooms"].values()


def test_the_zooms_farther_out_are_the_same_tiles_smaller(tmp_path):
    """One step out past the zoom that shows all of it, the layer was gone."""
    from PIL import Image
    m = mapper()
    m.addLayer(classes(tmp_path / "c.tif"), {"autoViz": True}, "Classes")
    (b,), _ = baked(m, max_bytes=10**7)
    (plain,), _ = baked(m)
    first = min(map(zoom_of, plain["tiles"]))
    assert min(map(zoom_of, b["tiles"])) == first - 4
    for k, uri in b["tiles"].items():
        if zoom_of(k) < first:
            a = np.asarray(Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("RGBA"))
            assert {tuple(int(v) for v in c) for c in a[a[..., 3] > 0][:, :3]} <= {(0x22, 0x8B, 0x22), (0x1F, 0x78, 0xB4)}


def test_a_large_vector_layer_gives_its_features_around_the_view(tmp_path, monkeypatch):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point
    path = tmp_path / "points.gpkg"
    gpd.GeoDataFrame({"n": range(400)}, geometry=[Point(-105 + 0.01 * (i % 20), 40 + 0.01 * (i // 20)) for i in range(400)],
                     crs=4326).to_file(path)
    m = mapper()
    m.addLayer(str(path), {"serve": True}, "Points")
    assert m._doc["layers"][0]["type"] == "vector"  # served a view at a time
    monkeypatch.setattr(_bake, "VECTOR_WHOLE_MAX", 100)
    view = [-105.001, 39.999, -104.959, 40.041]
    doc = _bake.bake(m._doc, inline=True, view=view)
    src = doc["layers"][0]["source"]
    assert src["near"] == {"features": len(src["geojson"]["features"]), "of": 400}
    assert 25 <= len(src["geojson"]["features"]) < 60
    monkeypatch.setattr(_bake, "VECTOR_VIEW_MAX", 10)
    with pytest.raises(ValueError, match="where the map opens"):
        _bake.bake(m._doc, inline=True, view=view)
    assert "near" not in _bake.bake(m._doc, inline=True)["layers"][0]["source"]


def world(path, n=1440):
    """A quarter-degree world grid, as a weather model's."""
    yy, xx = np.mgrid[0:n // 2, 0:n] / n
    a = (20 + 15 * np.cos(6.28 * yy) + 5 * np.sin(30 * xx)).astype("float32")[None]
    return write_cog(a, str(path), from_origin(-180, 90, 360 / n, 360 / n), "EPSG:4326", band_names=["t"])


UNITED_STATES = [-154.5, -3, -42.5, 82.8]  # what a 1,280 px map at zoom 4 shows


def test_a_world_grid_opened_on_a_country_is_sharp_there(tmp_path, monkeypatch):
    """Both fit in four tiles at zoom 1, so the world was read first, and a
    day of hourly steps had no time left for anything deeper."""
    import time
    m = mapper()
    m.addTimeLapse([world(tmp_path / f"{i}.tif") for i in range(3)], {"min": 0, "max": 40}, "Temperature")
    top = m._doc["layers"][0]["source"]["maxZoom"]
    read = []
    real = _bake._Tiles.uris

    def slow(self, z, x, y, *a):
        read.append(z)
        if z <= 1:
            time.sleep(0.5)  # a tile that spans the world
        return real(self, z, x, y, *a)
    monkeypatch.setattr(_bake._Tiles, "uris", slow)
    doc = _bake.bake(m._doc, inline=True, max_bytes=10**7, max_seconds=1, view=UNITED_STATES)
    frames = [f["baked"] for f in doc["layers"][0]["source"]["frames"]]
    area = _bake._around(m._doc["layers"][0]["source"]["bounds"], UNITED_STATES)
    seen = min(top, _bake.extent_zoom(area) + 2)
    assert read[0] == seen and all(b["maxZoom"] >= seen for b in frames), (read[:3], seen)
    for b in frames:
        assert {f"{seen}/{x}/{y}" for x, y in _bake.tiles_covering(UNITED_STATES, seen)} <= b["tiles"].keys()
        assert any(zoom_of(k) == 0 for k in b["tiles"])  # zoomed out, made from the same tiles


def test_a_first_zoom_around_the_view_too_heavy_is_one_less(tmp_path):
    m = mapper()
    m.addLayer(world(tmp_path / "w.tif"), {"min": 0, "max": 40}, "Temperature")
    (b,), _ = baked(m, view=UNITED_STATES, max_bytes=10**7)
    area = _bake._around(bounds_of(m), UNITED_STATES)
    seen = _bake.extent_zoom(area) + 2
    limit = int(0.8 * sum(len(b["tiles"][f"{seen}/{x}/{y}"]) for x, y in _bake.tiles_covering(area, seen)))
    (less,), _ = baked(m, view=UNITED_STATES, max_bytes=limit)
    assert less["tiles"] and less["maxZoom"] == seen - 1
    assert sum(map(len, less["tiles"].values())) <= limit
    with pytest.raises(ValueError, match="Temperature.*smaller area"):
        baked(m, view=UNITED_STATES, max_bytes=100)


def test_a_heavy_vector_layer_leaves_out_its_heaviest_fields(tmp_path):
    """Riyadh's roads carried each shape again as text, and lists of ids:
    three quarters of a page that was refused as too large."""
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import LineString
    path = tmp_path / "roads.gpkg"
    lines = [LineString([(46 + i / 1e3, 24.123456789), (46.0001234567 + i / 1e3, 24.2)]) for i in range(300)]
    gpd.GeoDataFrame({"road": [f"class {i % 3}" for i in range(300)], "speed": range(300),
                      "wkt": [g.wkt * 5 for g in lines], "ids": ["8f5355d22d690ac" * 20] * 300},
                     geometry=lines, crs=4326).to_file(path)
    m = mapper()
    m.addLayer(str(path), {"serve": True, "colorProperty": "speed", "min": 0, "max": 300,
                           "palette": ["ffffff", "000000"], "outFields": ["ids"]}, "Roads")
    plain = _bake.bake(m._doc, inline=True)["layers"][0]["source"]
    assert "without" not in plain and set(plain["geojson"]["features"][0]["properties"]) >= {"road", "wkt", "ids"}
    assert plain["geojson"]["features"][0]["geometry"]["coordinates"][0] == [46.0, 24.1234568]  # to a centimeter
    src = _bake.bake(m._doc, inline=True, max_bytes=200_000)["layers"][0]["source"]
    assert src["without"] == ["wkt"]  # not "ids", which is heavier still than the rest but was asked for
    kept = src["geojson"]["features"][0]["properties"]
    assert {"road", "speed", "ids"} <= set(kept) and "wkt" not in kept


def test_a_world_layer_opened_on_a_neighborhood_is_planned_without_listing_its_tiles(monkeypatch):
    """A worldwide layer on a map opened on a few blocks is seen at about zoom
    16, where the world is 4.3 billion tiles: they are counted, never listed."""
    world, blocks = [-180, -85, 180, 85], [-95.375, 29.755, -95.365, 29.765]
    listing = _bake.tiles_covering

    def small_lists_only(bounds, z):
        assert _bake.tile_count(bounds, z) <= 1_000_000, f"listed {_bake.tile_count(bounds, z):,} tiles at zoom {z}"
        return listing(bounds, z)

    monkeypatch.setattr(_bake, "tiles_covering", small_lists_only)
    for b in (world, blocks, [-106, 25, -93, 37]):
        assert [_bake.tile_count(b, z) for z in range(9)] == [len(listing(b, z)) for z in range(9)]
    assert _bake.tile_count(world, 16) > 4_000_000_000
    area = _bake._around(world, blocks)
    assert area is not None and area[0] < blocks[0] < blocks[2] < area[2]
    layer = {"name": "world", "type": "cog", "source": {"bounds": world, "maxZoom": 18}}
    plan = _bake._plan_zooms([layer], 4000, blocks)[id(layer)]
    assert plan[0] == (_bake.extent_zoom(area), area) and any(a is None for z, a in plan)
