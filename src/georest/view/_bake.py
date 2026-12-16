"""Baking COG tiles into an exported page, so it draws without the view
server: in a folder beside the HTML, or inline as data URIs.

An exported page has no server to ask for values, so its Query and Chart
area read tile colors, and say so on the card.

A page with a size or time limit (geeViz's hosted maps) gives ``max_bytes``
and ``max_seconds``: its layers are then baked as deep as those allow.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import base64
import copy
import io
import json
import math
import os
import time
import warnings
from concurrent.futures import ThreadPoolExecutor

#: Tiles baked over all COG layers of one page, at most. Each layer gets its
#: extent zoom; deeper zooms are added a zoom at a time to every layer, the
#: top of the map first, until the next would pass it.
COG_TILE_BUDGET = 4000
#: The largest inline page (tiles as data URIs), in bytes.
INLINE_MAX_BYTES = 25 * 1024 * 1024
#: Tiles of one picture read at once while baking (a remote COG's are mostly waiting).
BAKE_WORKERS = 8
#: WebP quality of an inline photo's tiles (a three band layer).
PHOTO_QUALITY = 85
_MAX_LAT = 85.05112878


def _tile_xy(lon, lat, z):
    n = 2 ** z
    lat = max(-_MAX_LAT, min(_MAX_LAT, lat))
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def tiles_covering(bounds, z) -> list:
    """[(x, y)] of the Web Mercator tiles covering bounds [w, s, e, n] at z."""
    w, s, e, n = bounds
    x0, y0 = _tile_xy(w, n, z)
    x1, y1 = _tile_xy(e, s, z)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def extent_zoom(bounds, most=4) -> int:
    """The highest zoom at which bounds fit in ``most`` tiles."""
    z = 0
    while z < 24 and len(tiles_covering(bounds, z + 1)) <= most:
        z += 1
    return z


def _frames(layer):
    src = layer["source"]
    if layer["type"] == "cog":
        return [src]
    return src["frames"]


#: The most features a served vector layer may put into a saved page.
VECTOR_BAKE_MAX = 200000


def _bake_vector(layer):
    """A served vector layer, as the GeoJSON layer it becomes in a saved
    page (which has no server to ask for each view): its features, filtered
    by its where, with its renderer's legend."""
    from .. import vector
    from ._vectorroutes import _REGISTRY
    entry = _REGISTRY.get(layer["source"].get("id"))
    if entry is None:
        raise ValueError(f"{layer['name']}: its vector source is no longer registered; add the layer again.")
    src = entry["source"]
    esri = (layer.get("viz") or {}).get("esri") or {}
    count = src.info()["count"]
    if count > VECTOR_BAKE_MAX and not esri.get("where"):
        raise ValueError(f"{layer['name']} has {count:,} features, more than a saved page holds "
                         f"({VECTOR_BAKE_MAX:,}). Filter it with viz['where'], or save a smaller area "
                         "(georest.vector.read_vector(..., bbox=...)).")
    df = src.read(where=esri.get("where"))
    if len(df) > VECTOR_BAKE_MAX:
        raise ValueError(f"{layer['name']}: {len(df):,} features pass its where, more than a saved page holds "
                         f"({VECTOR_BAKE_MAX:,}).")
    viz = {k: v for k, v in (layer.get("viz") or {}).items() if k not in ("esri",)}
    drawing = entry.get("drawingInfo") or {}
    r = drawing.get("renderer") or {}
    if r.get("type") == "uniqueValue":
        infos = r["uniqueValueInfos"]
        viz.update({"classProperty": r["field1"], "class_values": [i["value"] for i in infos],
                    "class_names": [i["label"] for i in infos],
                    "class_palette": ["".join(f"{c:02x}" for c in i["symbol"]["color"][:3]) for i in infos]})
        viz["legend"] = {"type": "classes", "title": layer["name"],
                         "items": [{"label": i["label"], "color": "#" + c} for i, c in
                                   zip(infos, viz["class_palette"])]}
    elif r.get("type") == "classBreaks":
        breaks = r["classBreakInfos"]
        viz.update({"colorProperty": r["field"], "min": r.get("minValue"), "max": breaks[-1]["classMaxValue"],
                    "palette": ["".join(f"{c:02x}" for c in b["symbol"]["color"][:3]) for b in breaks]})
        viz["legend"] = {"type": "ramp", "title": layer["name"], "min": viz["min"], "max": viz["max"],
                         "palette": ["#" + c for c in viz["palette"]], "labels": [f"{viz['min']:g}", f"{viz['max']:g}"]}
    layer["type"] = "geojson"
    layer["source"] = {"geojson": vector._geojson(df)}
    layer["viz"] = viz
    print(f"Saved {len(df):,} features of {layer['name']} in the page.", flush=True)


_EXT = {"png": "png", "jpg": "jpg", "webp": "webp", "avif": "avif"}


def _photo_uri(png) -> str:
    """A photo's tile as a WebP data URI, about a seventh of its PNG: the page
    then holds a zoom or two more of it. Only for three band pictures: a
    class, a ramp or a wind tile carries its values in its exact colors."""
    from PIL import Image
    out = io.BytesIO()
    Image.open(io.BytesIO(png)).save(out, "WEBP", quality=PHOTO_QUALITY)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")


class _Tiles:
    """One raster layer's tiles on their way into a page: how to read them
    (``read(z, x, y)``: bytes or None for each frame), and those kept."""

    def __init__(self, layer, zooms):
        self.layer, self.zooms = layer, zooms
        self.bounds = layer["source"]["bounds"]
        self.archive = layer.get("type") == "tilearchive"
        self.done = []          # zooms baked
        self.per_tile = (0, 0)  # (bytes, seconds) of a tile position at the last zoom baked
        if self.archive:
            from ._archives import REGISTRY
            entry = REGISTRY.get(layer["source"].get("id"))
            if entry is None:
                raise ValueError(f"{layer['name']}: its tile archive is no longer registered; add the layer again.")
            archive = entry["archive"]
            info = archive.info()
            self.ext = _EXT.get(info["tile_type"], "png")
            self.media = info["media_type"]
            self.photo = [False]
            self.read = lambda z, x, y: [archive.tile(z, x, y)]
        else:
            from ._cogroutes import REGISTRY
            entries = []
            for frame in _frames(layer):
                entry = REGISTRY.get(frame.get("id"))
                if entry is None:
                    raise ValueError(f"{layer['name']}: its COG is no longer registered; add the layer again.")
                entries.append(entry)
            self.ext, self.media = "png", "image/png"
            self.photo = [getattr(e.plan, "mode", None) == "rgb" for e in entries]
            # every frame of a tile in turn: a time lapse's frames share their
            # chunks (a Zarr chunk holds many time steps), which are then read
            # while still in the chunk cache, not again for each frame
            self.read = lambda z, x, y: [e.source.tile(z, x, y, e.plan) for e in entries]
        self.tiles = [{} for _ in self.photo]

    def uris(self, z, x, y):
        from ..cog import TRANSPARENT_PNG
        out = []
        for data, photo in zip(self.read(z, x, y), self.photo):
            if data is None or data == TRANSPARENT_PNG:
                out.append(None)
            elif photo:
                out.append(_photo_uri(data))
            else:
                out.append(f"data:{self.media};base64," + base64.b64encode(data).decode("ascii"))
        return out

    def write(self, folder, z, x, y):
        for fi, data in enumerate(self.read(z, x, y)):
            if data is None:
                continue
            parts = [self.layer["id"]] + ([] if self.archive else [str(fi)]) + [str(z), str(x)]
            d = os.path.join(folder, *parts)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f"{y}.{self.ext}"), "wb") as f:
                f.write(data)


def _each(pool, tiles, job, positions):
    """``job(x, y)`` over tile positions, in order: of one picture, several at
    once (the first alone, so the others find the file's header read); of a
    time lapse, one after another, since tiles read together need more chunks
    than the chunk cache holds (see ``_Tiles.read``)."""
    if len(tiles.photo) > 1:
        yield from ((p, job(*p)) for p in positions)
    elif positions:
        yield positions[0], job(*positions[0])
        yield from zip(positions[1:], pool.map(lambda p: job(*p), positions[1:]))


def _inline_too_big():
    return ValueError(f"The inline page would pass {INLINE_MAX_BYTES:,} bytes of tiles. Give a filename, "
                      "export_html(filename), to write the tiles in a folder beside the page, or lower "
                      "tile_budget.")


def _plan_zooms(layers, tile_budget) -> dict:
    """{id(layer): [zooms]} for the raster layers (COGs and tile archives):
    each gets its extent zoom, then the budget goes a zoom at a time to
    every layer, from the top of the map (the layer added last, the one it
    shows) down, while each next zoom fits."""
    plans, steps, used = {}, [], 0
    for layer in layers:
        archive = layer.get("type") == "tilearchive"
        if not (archive or str(layer.get("type", "")).startswith("cog")):
            continue
        nframes = 1 if archive else len(_frames(layer))
        bounds = layer["source"]["bounds"]
        top = int(layer["source"].get("maxZoom", 18))
        # wind particles read u/v tiles no deeper than windMaxTileZoom
        wind_top = (layer.get("viz") or {}).get("windMaxTileZoom")
        if wind_top is not None:
            top = min(top, int(wind_top))
        z0 = min(max(extent_zoom(bounds), int(layer["source"].get("minZoom", 0))), top)
        n0 = len(tiles_covering(bounds, z0)) * nframes
        if archive and used + n0 > tile_budget:
            # an archive that starts deep (imagery from zoom 12) can need
            # hundreds of tiles at its first zoom: left served, not baked
            plans[id(layer)] = []
            print(f"{layer['name']} is not baked: its shallowest zoom ({z0}) needs {n0:,} tiles, more than the "
                  f"budget of {tile_budget:,} leaves; the page draws it only while the view server runs.", flush=True)
            continue
        plans[id(layer)] = [z0]
        used += n0
        steps.append((layer, bounds, top, nframes))
    growing = list(reversed(steps))
    while growing:
        still = []
        for layer, bounds, top, nframes in growing:
            zooms = plans[id(layer)]
            z = zooms[-1] + 1
            n = len(tiles_covering(bounds, z)) * nframes if z <= top else None
            if n is not None and used + n <= tile_budget:
                zooms.append(z)
                used += n
                still.append((layer, bounds, top, nframes))
        growing = still
    return plans


def _bake_rasters(work, folder, max_bytes, max_seconds):
    """Read every layer's planned zooms: its extent zoom first, then a zoom
    at a time for every layer from the top of the map down. With ``max_bytes``
    or ``max_seconds`` a layer stops before the zoom that would pass one."""
    from rasterio.errors import NotGeoreferencedWarning
    # PNGs written side by side can warn about each other's in-memory dataset
    # (see cog._source._RASTERIZE_LOCK); warning filters are the process's, so
    # they are put back only after the last thread is done with them
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        pool = ThreadPoolExecutor(BAKE_WORKERS, thread_name_prefix="georest-bake")
        try:
            _bake_zooms(pool, work, folder, max_bytes, max_seconds)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)


def _bake_zooms(pool, work, folder, max_bytes, max_seconds):
    size, start = 0, time.monotonic()
    rounds = [[(w, w.zooms[0]) for w in work]]
    for i in range(1, max((len(w.zooms) for w in work), default=0)):
        rounds.append([(w, w.zooms[i]) for w in reversed(work) if i < len(w.zooms)])
    stopped = set()
    for i, steps in enumerate(rounds):
        for w, z in steps:
            if id(w) in stopped:
                continue
            positions = tiles_covering(w.bounds, z)
            began = time.monotonic()
            if i:
                tile_bytes, tile_seconds = w.per_tile
                if ((max_bytes is not None and size + len(positions) * tile_bytes > max_bytes)
                        or (max_seconds is not None
                            and began - start + len(positions) * tile_seconds > max_seconds)):
                    stopped.add(id(w))
                    continue
            grew, kept = 0, [{} for _ in w.tiles]
            if folder:
                for _ in _each(pool, w, lambda x, y, w=w, z=z: w.write(folder, z, x, y), positions):
                    pass
            else:
                for (x, y), uris in _each(pool, w, lambda x, y, w=w, z=z: w.uris(z, x, y), positions):
                    for fi, uri in enumerate(uris):
                        if uri is not None:
                            kept[fi][f"{z}/{x}/{y}"] = uri
                            grew += len(uri)
                    if max_bytes is None and size + grew > INLINE_MAX_BYTES:
                        raise _inline_too_big()
                if max_bytes is not None and size + grew > max_bytes:
                    if not i:
                        raise ValueError(f"{w.layer['name']}: its tiles at zoom {z}, which shows all of it, pass "
                                         f"the {max_bytes:,} bytes the page has left for them. Map a smaller "
                                         "area, or fewer layers or frames.")
                    stopped.add(id(w))  # heavier than its last zoom said: without this zoom
                    continue
            for fi, tiles in enumerate(kept):
                w.tiles[fi].update(tiles)
            size += grew
            w.done.append(z)
            w.per_tile = (grew / len(positions), (time.monotonic() - began) / len(positions))


def bake(doc, filename=None, inline=False, tile_budget=COG_TILE_BUDGET, max_bytes=None, max_seconds=None) -> dict:
    """A copy of ``doc`` whose COG layers carry baked tiles: written under
    ``<stem>_tiles/`` beside ``filename``, or inline (``inline=True`` or no
    filename). A raster tile archive's (PMTiles, MBTiles) tiles are copied
    the same way, from its extent zoom to its deepest, within the same
    budget; a served vector layer becomes the GeoJSON it holds. Prints the
    zooms baked for each layer.

    ``max_bytes`` (what an inline page grows by: the tiles, and the features
    of served vector layers, which come first) and ``max_seconds`` stop the
    layers at the deepest zoom that stays within them, where an inline page
    without ``max_bytes`` is refused past 25 MB. Every layer gets the zoom
    that shows all of it, whatever the time that takes."""
    doc = copy.deepcopy(doc)
    inline = inline or not filename
    folder = None
    if not inline:
        stem = os.path.splitext(os.path.basename(filename))[0]
        folder = (os.path.join(os.path.dirname(os.path.abspath(filename)), f"{stem}_tiles"), f"{stem}_tiles")
    plans = _plan_zooms(doc["layers"], tile_budget)
    work = []
    for layer in doc["layers"]:
        if layer.get("type") == "vector":
            _bake_vector(layer)
            if max_bytes is not None:
                max_bytes = max(0, max_bytes - len(json.dumps(layer["source"])))
        elif plans.get(id(layer)):  # empty: past the budget at its first zoom (see _plan_zooms)
            work.append(_Tiles(layer, plans[id(layer)]))
    _bake_rasters(work, folder and folder[0], max_bytes, max_seconds)
    for w in work:
        layer, top = w.layer, w.done[-1]
        if w.archive:
            if folder:
                baked = {"url": f"{folder[1]}/{layer['id']}/{{z}}/{{x}}/{{y}}.{w.ext}", "maxZoom": top}
            else:
                baked = {"tiles": w.tiles[0], "maxZoom": top}
            layer["source"] = {"bounds": w.bounds, "baked": baked, "maxZoom": top,
                               "minZoom": layer["source"].get("minZoom", 0), "format": layer["source"].get("format")}
        else:
            # past the zoom baked the particles would find no u/v tiles: they
            # ask for the deepest baked, scaled up
            viz = layer.get("viz") or {}
            if viz.get("windMaxTileZoom") is not None:
                viz["windMaxTileZoom"] = min(int(viz["windMaxTileZoom"]), top)
            for fi, frame in enumerate(_frames(layer)):
                if folder:
                    frame["baked"] = {"url": f"{folder[1]}/{layer['id']}/{fi}/{{z}}/{{x}}/{{y}}.png", "maxZoom": top}
                else:
                    frame["baked"] = {"tiles": w.tiles[fi], "maxZoom": top}
        count = len(w.tiles) * sum(len(tiles_covering(w.bounds, z)) for z in w.done)
        print(f"Baked zooms {w.done[0]}-{top} for {layer['name']} ({count} tiles).", flush=True)
    doc["cog"] = {"base": None}
    return doc
