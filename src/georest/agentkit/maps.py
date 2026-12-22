"""One georest map for an agent: add layers by reference, check that each one
opens and has data in view, preview them as PNGs, export a static page, open
it in a browser.

The checks and previews read tiles in process from the layer's own source
(a COG, a Zarr or NetCDF array, a STAC asset, a vector file or service); no
browser and no view server are needed for them.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import math
import os
import pathlib
import re
from typing import Any

import numpy as np

_RASTER = ("cog", "multidim", "stac")
#: viridis, for a continuous band added without a palette
STRETCH_PALETTE = ["440154", "3b528b", "21918c", "5ec962", "fde725"]


def _extent_zoom(bounds) -> int:
    w, s, e, n = bounds
    span = max(e - w, (n - s) * 1.5, 1e-6)
    return int(max(0, min(18, math.floor(math.log2(360.0 / span)))))


def _tile_bounds(z, x, y):
    n = 2 ** z
    w = x / n * 360 - 180
    e = (x + 1) / n * 360 - 180
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return w, south, e, north


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "layer"


class MapSession:
    """A georest Map plus what an agent needs around it."""

    def __init__(self):
        import georest.view as gv
        self._map = type(gv.Map)()
        self._layers: list[dict] = []
        self._view: tuple[float, float, int] | None = None

    # -- layers -------------------------------------------------------------
    def add(self, source: Any, viz: dict | None = None, name: str | None = None, visible: bool = True) -> dict:
        """Add ``source`` (a path, URL, search row or STAC row); ``{"added": name}``
        or ``{"error"}`` (nothing is added then)."""
        from georest.view._inputs import classify
        viz = dict(viz or {})
        note = None
        try:
            kind, value = classify(source)
            if kind == "cog" and isinstance(source, str) and "://" not in source and not os.path.exists(source):
                raise FileNotFoundError(f"no such file: {source}")
            label = name or (os.path.basename(str(source).rstrip("/")) if isinstance(source, str)
                             else str(getattr(source, "get", lambda k, d=None: d)("id") or "layer"))
            try:
                self._map.addLayer(source, viz, label, visible)
            except ValueError as exc:
                if "no classes" not in str(exc) or kind not in _RASTER or ("min" in viz and "max" in viz):
                    raise
                lo, hi = self._stretch({"source": value if kind in ("cog", "multidim") else source, "kind": kind})
                viz = {**viz, "min": lo, "max": hi, "palette": viz.get("palette") or STRETCH_PALETTE}
                note = (f"No min/max given: stretched to the 2nd-98th percentile in view ({lo:g} to {hi:g}). "
                        "Pass viz to change it.")
                self._map.addLayer(source, viz, label, visible)
        except Exception as exc:  # noqa: BLE001 - the agent gets the reason
            return {"error": f"{type(exc).__name__}: {exc}"}
        # a row's raster is read from what classify resolved (its url), not the row
        stored = value if kind in ("cog", "multidim") else source
        self._layers.append({"name": label, "source": stored, "kind": kind, "viz": viz, "visible": visible})
        out = {"added": label, "kind": kind, "viz": viz}
        if note:
            out["note"] = note
        return out

    def _stretch(self, layer) -> tuple[float, float]:
        """The 2nd and 98th percentiles of the first band in view."""
        _, tiles = self._read(layer)
        vals = [a[0].compressed() for a in tiles.values() if np.ma.count(a[0])]
        if not vals:
            return 0.0, 1.0
        lo, hi = (float(v) for v in np.percentile(np.concatenate(vals), [2, 98]))
        return lo, (hi if hi > lo else lo + 1.0)

    def layers(self) -> list[dict]:
        return [{"name": l["name"], "kind": l["kind"], "visible": l["visible"], "viz": l["viz"]}
                for l in self._layers]

    def clear(self) -> dict:
        import georest.view as gv
        self._map = type(gv.Map)()
        self._layers = []
        return {"cleared": True}

    def set_view(self, lon: float, lat: float, zoom: int) -> dict:
        self._view = (float(lon), float(lat), int(zoom))
        self._map.setCenter(float(lon), float(lat), int(zoom))
        return {"view": {"lon": lon, "lat": lat, "zoom": int(zoom)}}

    # -- reading ------------------------------------------------------------
    def _raster_source(self, layer):
        src = layer["source"]
        if layer["kind"] == "cog":
            from georest.cog import open_cog
            return open_cog(src)
        if layer["kind"] == "multidim":
            from georest.multidim import open_multidim
            return open_multidim(src)
        from georest.agentkit.inspect import inspect_reference
        from georest.cloud import open_asset
        row = src.to_dict() if hasattr(src, "to_dict") else dict(src)
        key = inspect_reference(row).get("first_raster_asset")
        return open_asset(row, key)

    def _tiles(self, bounds):
        """(z, [(x, y)]) to read: around the view, or the layer's extent."""
        from georest.view._bake import tiles_covering
        if self._view:
            lon, lat, z = self._view
            n = 2 ** z
            x = int((lon + 180) / 360 * n)
            y = int((1 - math.asinh(math.tan(math.radians(max(-85.05, min(85.05, lat))))) / math.pi) / 2 * n)
            return z, [(xx, yy) for yy in (y - 1, y, y + 1) for xx in (x - 1, x, x + 1) if 0 <= xx < n and 0 <= yy < n]
        z = _extent_zoom(bounds)
        return z, tiles_covering(bounds, z)

    def _read(self, layer):
        """{(z, x, y): masked array} of the tiles in view, for a raster layer."""
        src = self._raster_source(layer)
        z, tiles = self._tiles(src.describe().bounds_4326)
        out = {}
        for x, y in tiles:
            a = src.tile_array(z, x, y)
            if a is not None:
                out[(z, x, y)] = a
        return src, out

    def _vector_frame(self, layer):
        from georest.vector import open_vector
        v = open_vector(layer["source"])
        bounds = v.info().get("bounds")
        if self._view:
            z, tiles = self._tiles(bounds)
            boxes = [_tile_bounds(z, x, y) for x, y in tiles]
            bounds = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                      max(b[2] for b in boxes), max(b[3] for b in boxes)]
        return v.read(bbox=bounds)

    def check(self) -> list[dict]:
        """Per layer: pass, fail (with the error) or blank (no data in view)."""
        out = []
        for layer in self._layers:
            row = {"name": layer["name"]}
            try:
                if layer["kind"] in _RASTER:
                    _, tiles = self._read(layer)
                    has = any(np.ma.count(a) > 0 for a in tiles.values())
                    row["status"] = "pass" if has else "blank"
                elif layer["kind"] == "vector":
                    row["status"] = "pass" if len(self._vector_frame(layer)) else "blank"
                else:
                    row.update(status="pass", note="not checked in process")
            except Exception as exc:  # noqa: BLE001
                row.update(status="fail", error=f"{type(exc).__name__}: {exc}")
            out.append(row)
        return out

    # -- pictures and pages -------------------------------------------------
    def _render_raster(self, layer) -> "Image.Image | None":
        from PIL import Image
        src, tiles = self._read(layer)
        if not tiles:
            return None
        xs = sorted({k[1] for k in tiles})
        ys = sorted({k[2] for k in tiles})
        info = src.describe()
        first = next(iter(tiles.values()))
        bands = first.shape[0]
        canvas = np.zeros((len(ys) * 256, len(xs) * 256, 4), dtype=np.uint8)
        classes = (info.classes or {}).get(info.bands[0]) if info.bands else None
        viz = layer["viz"]
        values = np.ma.concatenate([a[:min(bands, 3)].reshape(min(bands, 3), -1) for a in tiles.values()], axis=1)
        lo = viz.get("min")
        hi = viz.get("max")
        if lo is None or hi is None:
            comp = values.compressed() if np.ma.count(values) else np.array([0.0, 1.0])
            lo, hi = (float(v) for v in np.percentile(comp, [2, 98])) if lo is None and hi is None else (lo or 0, hi or 1)
        for (z, x, y), a in tiles.items():
            r0, c0 = ys.index(y) * 256, xs.index(x) * 256
            mask = np.ma.getmaskarray(a[0])
            rgba = np.zeros((256, 256, 4), dtype=np.uint8)
            if classes:
                vals = np.ma.filled(a[0], 0)
                for value, (_, color) in classes.items():
                    c = color.lstrip("#")
                    rgba[vals == int(value), :3] = [int(c[i:i + 2], 16) for i in (0, 2, 4)]
            elif bands < 3 and viz.get("palette"):
                pal = np.array([[int(str(c).lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)] for c in viz["palette"]],
                               dtype=float)
                t = np.clip((np.ma.filled(a[0], lo).astype(float) - lo) / ((hi - lo) or 1), 0, 1) * (len(pal) - 1)
                i0 = np.floor(t).astype(int)
                i1 = np.minimum(i0 + 1, len(pal) - 1)
                f = (t - i0)[..., None]
                rgba[..., :3] = (pal[i0] * (1 - f) + pal[i1] * f).astype(np.uint8)
            else:
                chans = a[:3] if bands >= 3 else np.ma.stack([a[0]] * 3)
                scaled = np.clip((np.ma.filled(chans, lo).astype(float) - lo) / ((hi - lo) or 1), 0, 1) * 255
                rgba[..., :3] = np.moveaxis(scaled, 0, -1).astype(np.uint8)
            rgba[..., 3] = np.where(mask, 0, 255)
            canvas[r0:r0 + 256, c0:c0 + 256] = rgba
        return Image.fromarray(canvas, "RGBA")

    def preview(self, out_dir) -> list[str]:
        """PNG files (names in ``out_dir``) of each layer at the current view."""
        out_dir = pathlib.Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        names = []
        for layer in self._layers:
            fname = f"preview_{_slug(layer['name'])}.png"
            try:
                if layer["kind"] in _RASTER:
                    img = self._render_raster(layer)
                    if img is None:
                        continue
                    img.save(out_dir / fname)
                elif layer["kind"] == "vector":
                    import matplotlib
                    matplotlib.use("Agg")
                    import matplotlib.pyplot as plt
                    frame = self._vector_frame(layer)
                    if not len(frame):
                        continue
                    ax = frame.plot(figsize=(6, 6))
                    ax.set_title(layer["name"])
                    plt.savefig(out_dir / fname, dpi=100)
                    plt.close("all")
                else:
                    continue
            except Exception:  # noqa: BLE001 - check() reports why
                continue
            names.append(fname)
        return names

    def export(self, path) -> dict:
        """A static page at ``path`` with baked tiles; refused when a layer fails."""
        check = self.check()
        bad = [c for c in check if c["status"] == "fail"]
        if bad:
            return {"error": "some layers fail; fix or remove them first", "check": check}
        path = pathlib.Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._map.export_html(str(path))
        return {"path": str(path), "layers": [l["name"] for l in self._layers], "check": check}

    def view(self) -> dict:
        """Open the map in a browser through the local geoView server."""
        url = self._map.view(open_browser=True, open_iframe=False)
        return {"url": url, "check": self.check()}
