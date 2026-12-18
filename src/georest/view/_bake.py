"""Baking COG tiles into an exported page, so it draws without the view
server: in a folder beside the HTML, or inline as data URIs.

An exported page has no server to ask for values, so its Query and Chart
area read tile colors, and say so on the card.

A page with a size or time limit (geeViz's hosted maps) gives ``max_bytes``
and ``max_seconds``: its layers are then baked as deep as those allow. Given
the ``view`` it opens on too, a layer much larger than that (a country, the
globe) is baked deep around the view first, and shallow everywhere else.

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
from urllib.parse import quote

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


def tile_count(bounds, z) -> int:
    """How many tiles ``tiles_covering(bounds, z)`` lists, without listing
    them: a worldwide layer at zoom 16 is 4.3 billion."""
    w, s, e, n = bounds
    x0, y0 = _tile_xy(w, n, z)
    x1, y1 = _tile_xy(e, s, z)
    return max(x1 - x0 + 1, 0) * max(y1 - y0 + 1, 0)


def extent_zoom(bounds, most=4) -> int:
    """The highest zoom at which bounds fit in ``most`` tiles."""
    z = 0
    while z < 24 and tile_count(bounds, z + 1) <= most:
        z += 1
    return z


def _frames(layer):
    src = layer["source"]
    if layer["type"] == "cog":
        return [src]
    return src["frames"]


def _around(bounds, view):
    """The part of ``bounds`` in ``view`` and an eighth of it more on each
    side, or None when that is most of it (over half of its tiles at the zoom
    it would be seen at), or none of it."""
    if not view:
        return None
    w, s, e, n = view
    dx, dy = (e - w) / 8, (n - s) / 8
    area = [max(w - dx, bounds[0]), max(s - dy, bounds[1]), min(e + dx, bounds[2]), min(n + dy, bounds[3])]
    if area[0] >= area[2] or area[1] >= area[3]:
        return None
    z = extent_zoom(area) + 2
    return None if tile_count(area, z) * 2 > tile_count(bounds, z) else area


#: The most features a served vector layer may put into a saved page.
VECTOR_BAKE_MAX = 200000
#: Past this many, a page that opens on a view gets the features there only,
VECTOR_WHOLE_MAX = 5000
#: and at most this many of them.
VECTOR_VIEW_MAX = 50000


def _strings(value) -> set:
    """Every text in a nested dict or list."""
    if isinstance(value, str):
        return {value, *value.split(",")}
    if isinstance(value, dict):
        value = list(value.values())
    return set().union(*map(_strings, value)) if isinstance(value, (list, tuple)) else set()


def _lighter(geojson, keep, most) -> list:
    """Take fields out of ``geojson``'s features, the heaviest first, until
    it is under ``most`` bytes; never one in ``keep``. The fields taken out.
    A file made for analysis can carry a copy of each shape as text and
    lists of ids, several times the weight of the shapes themselves."""
    feats = geojson["features"]
    size = len(json.dumps(geojson))
    if size <= most:
        return []
    weight = {}
    for f in feats:
        for k, v in (f.get("properties") or {}).items():
            weight[k] = weight.get(k, 0) + len(json.dumps(k)) + len(json.dumps(v)) + 4
    out = []
    for k in sorted((k for k in weight if k not in keep), key=weight.get, reverse=True):
        for f in feats:
            (f.get("properties") or {}).pop(k, None)
        out.append(k)
        size -= weight[k]
        if size <= most:
            break
    return out


def _bake_vector(layer, view=None, most=None):
    """A served vector layer, as the GeoJSON layer it becomes in a saved
    page (which has no server to ask for each view): its features, filtered
    by its where, with its renderer's legend. Of a large layer on a page
    that opens on a ``view``, the features around it; the layer's source
    then says so (``near``: how many, of how many). Where they weigh more
    than ``most`` bytes, its heaviest fields are left out (``source["without"]``
    names them), except those its viz names."""
    from .. import vector
    from ._vectorroutes import _REGISTRY
    entry = _REGISTRY.get(layer["source"].get("id"))
    if entry is None:
        raise ValueError(f"{layer['name']}: its vector source is no longer registered; add the layer again.")
    src = entry["source"]
    esri = (layer.get("viz") or {}).get("esri") or {}
    count = src.info()["count"]
    count = None if count is None or count < 0 else count  # the format does not say
    near = None
    if view and (count is None or count > VECTOR_WHOLE_MAX):
        w, s, e, n = view
        dx, dy = (e - w) / 8, (n - s) / 8
        near = (max(w - dx, -180.0), max(s - dy, -90.0), min(e + dx, 180.0), min(n + dy, 90.0))
    if count is not None and count > VECTOR_BAKE_MAX and not esri.get("where") and not near:
        raise ValueError(f"{layer['name']} has {count:,} features, more than a saved page holds "
                         f"({VECTOR_BAKE_MAX:,}). Filter it with viz['where'], or save a smaller area "
                         "(georest.vector.read_vector(..., bbox=...)).")
    df = src.read(bbox=near, where=esri.get("where"))
    if near and len(df) > VECTOR_VIEW_MAX:
        raise ValueError(f"{layer['name']}: {len(df):,} features where the map opens, more than a saved page holds "
                         f"({VECTOR_VIEW_MAX:,}). Open closer in, or filter it with viz['where'].")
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
        viz.setdefault("strokeColor", "9e9e9e")  # a feature with no number
    layer["type"] = "geojson"
    if len(df):
        import numpy as np
        import shapely
        # a centimeter: the digits past it were a third of a shape's weight
        df = df.set_geometry(shapely.transform(df.geometry.values, lambda xy: np.round(xy, 7)), crs=df.crs)
    layer["source"] = {"geojson": vector._geojson(df)}
    if most is not None:
        # every field the layer's viz names: colored by, shown on hover, asked for
        without = _lighter(layer["source"]["geojson"], _strings([viz, esri]), most)
        if without:
            layer["source"]["without"] = without
    if near:
        layer["source"]["near"] = {"features": len(df), "of": count}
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


def _exact_uri(png) -> str:
    """A tile whose colors are read back as values or classes, as lossless
    WebP: the same pixels in about half the bytes of its PNG."""
    from PIL import Image
    out = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGBA").save(out, "WEBP", lossless=True, quality=60, method=3)
    media, data = ("webp", out.getvalue()) if out.tell() < len(png) else ("png", png)
    return f"data:image/{media};base64," + base64.b64encode(data).decode("ascii")


def _frames_tiles(entries, z, x, y) -> list:
    """The tile of every frame of a time lapse, in order. Steps of one
    dataset (a Zarr store's hours) read their cells together."""
    sources = [e.source for e in entries]
    keys = {s.batch_key() if hasattr(type(s), "tile_many") else None for s in sources}
    if len(sources) > 1 and len(keys) == 1 and None not in keys:
        return type(sources[0]).tile_many(sources, z, x, y, [e.plan for e in entries])
    return [e.source.tile(z, x, y, e.plan) for e in entries]


class _Tiles:
    """One raster layer's tiles on their way into a page: how to read them
    (``read(z, x, y)``: bytes or None for each frame), and those kept."""

    def __init__(self, layer, steps):
        self.layer, self.steps = layer, steps  # [(zoom, area, or None for all of it)]
        self.bounds = layer["source"]["bounds"]
        self.archive = layer.get("type") == "tilearchive"
        self.done = []          # steps baked
        self.per_tile = {}      # {whether around the view: (bytes, seconds) of a tile position, last zoom baked}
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
            self.read = lambda z, x, y: _frames_tiles(entries, z, x, y)
        self.tiles = [{} for _ in self.photo]

    def uris(self, z, x, y, each=map):
        """The tile of every frame as a data URI, None where it is empty;
        ``each`` maps over the frames (a pool's, to compress several at once)."""
        from ..cog import TRANSPARENT_PNG

        def uri(data, photo):
            if data is None or data == TRANSPARENT_PNG:
                return None
            if self.archive:  # as the archive stores it
                return f"data:{self.media};base64," + base64.b64encode(data).decode("ascii")
            return _photo_uri(data) if photo else _exact_uri(data)
        return list(each(uri, self.read(z, x, y), self.photo))

    def holds(self) -> dict:
        """{zoom: the tiles baked at it, [x0, y0, x1, y1], or None for all of them}"""
        out = {}
        for z, area in sorted(self.done, key=lambda step: step[1] is None):
            xs, ys = zip(*tiles_covering(area or self.bounds, z))
            out[z] = None if area is None else [min(xs), min(ys), max(xs), max(ys)]
        return out

    def weight(self) -> int:
        return sum(len(uri) for tiles in self.tiles for uri in tiles.values())

    def shrink(self, room, levels=4) -> dict:
        """Up to ``levels`` zooms farther out than the shallowest baked, from
        its tiles at half size each time, while they fit in ``room`` bytes: a
        page is zoomed out of, and the layer was gone one step past the zoom
        that shows all of it. What they hold, as ``holds`` says it."""
        from PIL import Image
        first = min(z for z, _ in self.done)
        whole = any(area is None for _, area in self.done)
        outer = {}
        for z in range(first - 1, max(first - levels, 0) - 1, -1):
            made = [{} for _ in self.tiles]
            for fi, photo in enumerate(self.photo):
                parents = {}
                for key, uri in self.tiles[fi].items():
                    cz, x, y = map(int, key.split("/"))
                    if cz == z + 1:
                        parents.setdefault((x // 2, y // 2), []).append((x % 2, y % 2, uri))
                for (x, y), children in parents.items():
                    tile = Image.new("RGBA", (256, 256))
                    for cx, cy, uri in children:
                        child = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).convert("RGBA")
                        # a class or a value is an exact color: never blended with its neighbor's
                        tile.paste(child.resize((128, 128), Image.BOX if photo else Image.NEAREST), (cx * 128, cy * 128))
                    png = io.BytesIO()
                    tile.save(png, "PNG")
                    made[fi][f"{z}/{x}/{y}"] = (
                        _photo_uri(png.getvalue()) if photo else _exact_uri(png.getvalue()))
            room -= sum(len(uri) for tiles in made for uri in tiles.values())
            if room < 0:
                break
            for tiles, more in zip(self.tiles, made):
                tiles.update(more)
            outer[z] = None if whole else [0, 0, 2 ** z - 1, 2 ** z - 1]
        return outer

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


def _steps(bounds, low, top, view):
    """The zooms to bake of a layer, in order: [(zoom, area, or None for all
    of it)]. Its extent zoom, then each deeper one; of a layer much larger
    than the view, the view first, to about the zoom it is seen at (two past
    the one that fits it in four tiles), then the layer's extent zoom, then
    the other zooms around the view, then deeper ones of all of it. Where
    both fit in four tiles at the same zoom (the United States, of a world
    grid), the zoom it is seen at comes first and alone: its tiles make the
    ones farther out (``_Tiles.shrink``), and a tile that spans the world
    can cost as much to read as all of those."""
    first = min(max(extent_zoom(bounds), low), top)
    whole = [(z, None) for z in range(first, top + 1)]
    area = _around(bounds, view)
    near = min(max(extent_zoom(area), low), top) if area else first
    seen = min(near + 2, top)
    if area is None or seen == first:
        return whole
    if near == first and tile_count(bounds, first) <= 4:
        return [(z, area) for z in range(seen, top + 1)] + whole
    return ([(z, area) for z in range(near, seen + 1)] + [(first, None)]
            + [(z, area) for z in [*range(first + 1, near), *range(seen + 1, top + 1)]] + whole[1:])


def _plan_zooms(layers, tile_budget, view=None) -> dict:
    """{id(layer): [(zoom, area or None)]} for the raster layers (COGs and
    tile archives): each gets its extent zoom (see ``_steps``), then the
    budget goes a zoom at a time to every layer, from the top of the map (the
    layer added last, the one it shows) down, while each next zoom fits."""
    plans, growing, used = {}, [], 0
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
        # particles read whole u/v tiles, not a piece of one farther out
        low = int(layer["source"].get("minZoom", 0))
        steps = _steps(bounds, low, top, view if wind_top is None else None)
        z0, area0 = steps[0]
        n0 = tile_count(area0 or bounds, z0) * nframes
        while area0 and used + n0 > tile_budget and z0 > max(extent_zoom(area0), low):  # many frames: one zoom less of each
            z0 -= 1
            n0 = tile_count(area0, z0) * nframes
            steps = [(z0, area0)] + steps
        if archive and used + n0 > tile_budget:
            # an archive that starts deep (imagery from zoom 12) can need
            # hundreds of tiles at its first zoom: left served, not baked
            plans[id(layer)] = []
            print(f"{layer['name']} is not baked: its shallowest zoom ({z0}) needs {n0:,} tiles, more than the "
                  f"budget of {tile_budget:,} leaves; the page draws it only while the view server runs.", flush=True)
            continue
        plans[id(layer)] = [steps[0]]
        used += n0
        growing.append((layer, bounds, steps[1:], nframes))
    growing.reverse()
    while growing:
        still = []
        for layer, bounds, steps, nframes in growing:
            while steps:
                (z, area), steps = steps[0], steps[1:]
                n = tile_count(area or bounds, z) * nframes
                if used + n <= tile_budget:
                    plans[id(layer)].append((z, area))
                    used += n
                    break
                # too many, and so are the deeper ones like it
                steps = [step for step in steps if (step[1] is None) != (area is None)]
            if steps:
                still.append((layer, bounds, steps, nframes))
        growing = still
    return plans


def _bake_rasters(work, folder, max_bytes, max_seconds):
    """Read every layer's planned zooms: its first (see ``_steps``), then a
    zoom at a time for every layer from the top of the map down. With
    ``max_bytes`` or ``max_seconds`` a layer stops before the zoom that would
    pass one."""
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
    rounds = [[(w, *w.steps[0]) for w in work]]
    for i in range(1, max((len(w.steps) for w in work), default=0)):
        rounds.append([(w, *w.steps[i]) for w in reversed(work) if i < len(w.steps)])
    stopped = set()  # (layer, whether around the view): no deeper
    for i, steps in enumerate(rounds):
        for w, z, area in steps:
            kind = (id(w), area is not None)
            if kind in stopped:
                continue
            positions = tiles_covering(area or w.bounds, z)
            read = w.tiles[0] if not folder else {}
            positions = [p for p in positions if f"{z}/{p[0]}/{p[1]}" not in read]  # not again, around the view
            began = time.monotonic()
            # all of a layer, after the part around the view: not timed yet
            untimed = i > 0 and area is None and False not in w.per_tile
            if i:
                tile_bytes, tile_seconds = w.per_tile.get(kind[1]) or (w.per_tile[True][0], 0)
                if ((max_bytes is not None and size + len(positions) * tile_bytes > max_bytes)
                        or (max_seconds is not None
                            and began - start + len(positions) * tile_seconds > max_seconds)):
                    stopped.add(kind)
                    continue
            # the zoom that has to fit: one less of a first zoom around the view
            # while that passes max_bytes
            least = z if i or area is None else max(extent_zoom(area), int(w.layer["source"].get("minZoom", 0)))
            while True:
                grew, kept = 0, [{} for _ in w.tiles]
                if folder:
                    for _ in _each(pool, w, lambda x, y, w=w, z=z: w.write(folder, z, x, y), positions):
                        pass
                    break
                late = heavy = False
                # a time lapse is read a tile at a time, here: its frames are compressed in the pool
                each = pool.map if len(w.photo) > 1 else map
                for n, ((x, y), uris) in enumerate(
                        _each(pool, w, lambda x, y, w=w, z=z, each=each: w.uris(z, x, y, each), positions), 1):
                    for fi, uri in enumerate(uris):
                        if uri is not None:
                            kept[fi][f"{z}/{x}/{y}"] = uri
                            grew += len(uri)
                    if max_bytes is None and size + grew > INLINE_MAX_BYTES:
                        raise _inline_too_big()
                    now = time.monotonic()
                    if untimed and max_seconds is not None and n == 1 and (
                            now - start + (now - began) * (len(positions) - 1) > max_seconds):
                        late = True
                        break
                    if max_bytes is not None and size + grew > max_bytes:
                        heavy = True
                        break
                if heavy and z > least:
                    z -= 1
                    positions = tiles_covering(area, z)
                    continue
                break
            if not folder and (late or heavy):
                if not i:
                    raise ValueError(f"{w.layer['name']}: its tiles at zoom {z}, which shows all of it, pass "
                                     f"the {max_bytes:,} bytes the page has left for them. Map a smaller "
                                     "area, or fewer layers or frames.")
                stopped.add(kind)  # slower or heavier than its last zoom said: without this zoom
                continue
            for fi, tiles in enumerate(kept):
                w.tiles[fi].update(tiles)
            size += grew
            w.done.append((z, area))
            if positions:
                w.per_tile[kind[1]] = (grew / len(positions), (time.monotonic() - began) / len(positions))


def bake(doc, filename=None, inline=False, tile_budget=COG_TILE_BUDGET, max_bytes=None, max_seconds=None,
         view=None) -> dict:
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
    that shows all of it, whatever the time that takes.

    ``view`` (w, s, e, n) is what an inline page opens on. Of a layer much
    larger than that, the zooms around it come first, and then whatever else
    of the layer the limits allow: ``baked["zooms"]`` says what the page
    holds at each zoom, None for all of it or the tiles [x0, y0, x1, y1], and
    the viewer enlarges the nearest zoom it has. Of a large vector layer, the
    page gets the features around the view (``source["near"]``)."""
    doc = copy.deepcopy(doc)
    inline = inline or not filename
    view = view if inline else None
    folder = None
    if not inline:
        stem = os.path.splitext(os.path.basename(filename))[0]
        # the page asks for its tiles by URL: a "#", "?" or "%" in the name is escaped there
        folder = (os.path.join(os.path.dirname(os.path.abspath(filename)), f"{stem}_tiles"), quote(f"{stem}_tiles"))
    plans = _plan_zooms(doc["layers"], tile_budget, view)
    work = []
    for layer in doc["layers"]:
        if layer.get("type") == "vector":
            # a third of the room is kept for pictures, when there are any
            _bake_vector(layer, view, max_bytes and int(max_bytes * (2 / 3 if any(plans.values()) else 1)))
            if max_bytes is not None:
                max_bytes = max(0, max_bytes - len(json.dumps(layer["source"])))
        elif plans.get(id(layer)):  # empty: past the budget at its first zoom (see _plan_zooms)
            work.append(_Tiles(layer, plans[id(layer)]))
    _bake_rasters(work, folder and folder[0], max_bytes, max_seconds)
    room = None if max_bytes is None or folder else max_bytes - sum(w.weight() for w in work)
    for w in work:
        layer, top = w.layer, max(z for z, _ in w.done)
        holds = w.holds()
        if room is not None:
            held = w.weight()
            holds.update(w.shrink(room))
            room -= w.weight() - held
        part = {"zooms": holds} if any(holds.values()) else {}
        if w.archive:
            if folder:
                baked = {"url": f"{folder[1]}/{layer['id']}/{{z}}/{{x}}/{{y}}.{w.ext}", "maxZoom": top}
            else:
                baked = {"tiles": w.tiles[0], "maxZoom": top, **part}
            layer["source"] = {"bounds": w.bounds, "baked": baked, "maxZoom": top,
                               "minZoom": min(layer["source"].get("minZoom", 0), *holds),
                               "format": layer["source"].get("format")}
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
                    frame["baked"] = {"tiles": w.tiles[fi], "maxZoom": top, **part}
        near = {z: area for z, area in w.done if area is not None}
        whole = [z for z, area in w.done if area is None]
        count = len(w.tiles) * sum(tile_count(near[z] if z not in whole else w.bounds, z) for z in {*near, *whole})
        said = [f"zooms {min(whole)}-{max(whole)}"] if whole else []
        if near and max(near) > max(whole, default=-1):
            said.append(f"zooms {min(near)}-{max(near)} around where the map opens")
        print(f"Baked {' and '.join(said)} for {layer['name']} ({count} tiles).", flush=True)
    doc["cog"] = {"base": None}
    return doc
