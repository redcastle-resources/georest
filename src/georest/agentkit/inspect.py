"""Everything there is to know about a dataset outside Earth Engine, for an
agent: what it is, where and when it covers, its bands and classes or its
fields, and the exact calls that map it and read it.

``inspect_reference`` takes what a search returns (a STAC row, a portal or
directory hit) or a raw reference (a URL, a ``catalog/collection[/item]``
string, a local path) and never raises: a reference it cannot open comes back
as ``{"error", "accepts", "did_you_mean"}``.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import urllib.parse
from typing import Any

from .suggest import did_you_mean

#: What inspect_reference opens, for error messages.
ACCEPTS = [
    "a search result row (search_datasets, stac_search, source_coop_search)",
    "catalog/collection or catalog/collection/item (STAC)",
    "a URL to a COG/GeoTIFF, Zarr, NetCDF, GeoParquet, GeoJSON, FlatGeobuf, GeoPackage, "
    "PMTiles or LAZ/COPC file",
    "an ArcGIS service or layer URL",
    "a local path to any of those (local servers only)",
]

_REMOTE_SCHEMES = ("http", "https", "s3", "gs", "gcs", "az", "abfs")


def _public_https(url: str) -> None:
    """Raise ValueError unless ``url`` is https on a public address."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("only public https:// URLs are read here")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve {parsed.hostname}: {exc}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise ValueError(f"{parsed.hostname} is not a public address")


def _gate(ref: str, allow_local: bool) -> None:
    """Refuse anything but a public https URL unless ``allow_local``.

    A hosted server refuses local paths, GDAL ``/vsi`` paths, plain http,
    non-public addresses and object stores (``gs://``, ``s3://``, ...), which
    it would read with its own credentials: give a bucket's public https URL.
    """
    if allow_local:
        return
    s = ref.strip()
    if s.lower().startswith("/vsi"):
        raise ValueError("GDAL /vsi paths are read only by a local server (georest-mcp --local)")
    scheme = urllib.parse.urlparse(s).scheme.lower()
    if scheme in ("http", "https"):
        _public_https(s)
        return
    if scheme in _REMOTE_SCHEMES[2:]:
        raise ValueError(f"a hosted server reads public https:// URLs only; give the {scheme}:// object's https URL")
    raise ValueError("local paths are read only by a local server (georest-mcp --local)")


_URL_KEYS = ("url", "data_url", "href")


def gate_ref(ref: Any, allow_local: bool) -> None:
    """Raise ValueError unless a hosted server may read ``ref``.

    ``ref`` is a string, a JSON object string, or a row (dict): its ``url``,
    ``data_url`` and ``href``, a STAC ``catalog`` given as a URL, and every
    asset ``href`` are each checked. A catalog given by name (``earth-search``)
    is georest's own and passes. ``allow_local`` (a local server) passes all.
    """
    if allow_local:
        return
    if isinstance(ref, str) and ref.strip().startswith("{"):
        try:
            ref = json.loads(ref)
        except ValueError:
            pass
    if hasattr(ref, "to_dict") and not isinstance(ref, dict):
        ref = ref.to_dict()
    if isinstance(ref, str):
        if "://" in ref or ref.strip().lower().startswith("/vsi") or not _as_row_is_catalog(ref):
            _gate(ref, allow_local)
        return
    if not isinstance(ref, dict):
        raise ValueError(f"cannot read a {type(ref).__name__}")
    for key in _URL_KEYS:
        if ref.get(key):
            _gate(str(ref[key]), allow_local)
    catalog = ref.get("catalog")
    if isinstance(catalog, str) and ("://" in catalog or "/" in catalog or "\\" in catalog):
        _gate(catalog, allow_local)
    for asset in (ref.get("assets") or {}).values() if isinstance(ref.get("assets"), dict) else ():
        if isinstance(asset, dict) and asset.get("href"):
            _gate(str(asset["href"]), allow_local)


def _check_catalog_name(s: str) -> None:
    """UnknownName for ``catalog/collection[/item]`` whose catalog is close to,
    but not, one georest knows (a path or file name is left alone)."""
    s = s.strip()
    parts = s.split("/")
    if ("://" in s or not 2 <= len(parts) <= 3 or not all(parts) or os.path.exists(s)
            or "." in parts[-1] or ":" in parts[0]):
        return
    names = _catalog_names()
    if parts[0] in names:
        return
    close = did_you_mean(parts[0], names)
    if close:
        raise UnknownName(f"no STAC catalog named {parts[0]!r}", close)


def _as_row_is_catalog(s: str) -> bool:
    """``catalog/collection[/item]`` naming a catalog georest knows."""
    parts = s.strip().split("/")
    return 2 <= len(parts) <= 3 and all(parts) and parts[0] in _catalog_names()


def _clean(v: Any) -> Any:
    """JSON-safe: tuples to lists, numpy scalars to Python, NaN to None."""
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except (ValueError, TypeError):
            return str(v)
    if isinstance(v, float) and v != v:
        return None
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)


def _how(source: Any, python: str, name: str | None = None) -> dict:
    call = {"action": "add", "source": source}
    if name:
        call["name"] = name
    return {"map_control": call, "python": python}


def _raster(info, ref, label: str) -> dict:
    """The fields every raster source shares, from a SourceInfo."""
    classes = info.classes or {}
    bands = []
    for b in info.bands:
        cls = classes.get(b) or {}
        bands.append({"name": b, "dtype": info.dtype, "nodata": info.nodata,
                      "classes": [{"value": k, "name": n, "color": c} for k, (n, c) in cls.items()]})
    return {"extent_4326": list(info.bounds_4326), "crs": info.crs, "resolution": info.resolution,
            "resolution_m": info.resolution_m, "bands": bands}


class UnknownName(ValueError):
    """A name that is not one of ``choices``; carries close matches."""

    def __init__(self, message: str, did_you_mean: list[str]):
        super().__init__(message)
        self.did_you_mean = did_you_mean


def _check_collection(catalog: str, collection: str) -> None:
    """UnknownName when ``catalog`` lists its collections and ``collection`` is not one."""
    from georest.cloud import stac
    try:
        ids = [str(i) for i in stac.collections(catalog)["id"]]
    except Exception:  # noqa: BLE001 - a catalog that will not list: the read says why
        return
    if ids and collection not in ids:
        raise UnknownName(f"no collection {collection!r} in STAC catalog {catalog!r}", did_you_mean(collection, ids))


def _stac_row(row: dict, allow_local: bool) -> dict:
    from georest.cloud import open_asset, stac
    catalog, collection = row.get("catalog"), row.get("collection")
    if catalog and collection:
        _check_collection(str(catalog), str(collection))
    item = row.get("id") if row.get("id") not in (None, collection) else None
    out = {"kind": "stac", "title": row.get("title") or item or collection, "source": f"stac:{catalog}",
           "catalog": catalog, "collection": collection, "item": item,
           "datetime": row.get("datetime"), "links": [u for u in (row.get("url"), row.get("href")) if u]}
    if not item:
        out["how_to_use"] = {"stac_search": {"catalog": catalog, "collections": [collection]},
                             "python": f"georest.cloud.stac.search({catalog!r}, {collection!r}, bbox=..., datetime=...)"}
        return out
    files = stac.assets(catalog, collection, item)
    out["assets"] = [{"key": r["key"], "title": r.get("title"), "media_type": r.get("type"),
                      "roles": r.get("roles"), "access": r.get("access")} for _, r in files.iterrows()]
    scene = {"catalog": catalog, "collection": collection, "id": item}
    raster_keys = [a["key"] for a in out["assets"]
                   if "tiff" in str(a["media_type"]).lower() and "data" in str(a["roles"] or "data")]
    if raster_keys:
        key = raster_keys[0]
        try:
            out["first_raster_asset"] = key
            out.update(_raster(open_asset(scene, key).describe(), scene, key))
        except Exception as exc:  # noqa: BLE001 - the listing still answers
            out["raster_error"] = f"{type(exc).__name__}: {exc}"
    out["how_to_use"] = _how(scene, f"georest.cloud.open_asset({scene!r}, {raster_keys[0]!r})"
                             if raster_keys else f"georest.cloud.stac.assets({catalog!r}, {collection!r}, {item!r})")
    return out


def _is_catalog_row(row: dict) -> bool:
    """A search row for a whole dataset that carries its own STAC catalog
    (Source Cooperative's): a ``catalog`` URL and no ``collection``."""
    cat = row.get("catalog")
    return isinstance(cat, str) and "://" in cat and not row.get("collection")


def _catalog_row(row: dict, allow_local: bool) -> dict:
    """Inspect a dataset through its STAC catalog: the collections in it,
    and for a one-collection catalog, the newest item's files."""
    from georest.cloud import stac
    catalog = row["catalog"]
    _gate(catalog, allow_local)
    cols = stac.collections(catalog)
    listed = [{k: r.get(k) for k in ("id", "title", "summary", "start", "end") if k in r}
              for _, r in cols.iterrows()]
    out = {"kind": "stac", "title": row.get("title") or row.get("id"), "source": f"stac:{catalog}",
           "catalog": catalog, "collections": listed,
           "links": [u for u in (row.get("url"), catalog) if u]}
    first = listed[0]["id"] if len(listed) == 1 else None
    out["how_to_use"] = {"python": f"georest.cloud.stac.search({catalog!r}, {first or '<collection>'!r}, bbox=..., datetime=...)"}
    if not first:
        return out
    scenes = stac.search(catalog, first, max_items=1)
    if len(scenes):
        item = scenes.iloc[0]["id"]
        found = _stac_row({"catalog": catalog, "collection": first, "id": item,
                           "title": out["title"]}, allow_local)
        found["collections"] = listed
        found["links"] = out["links"]
        return found
    out["collection"] = first
    return out


def _catalog_names() -> list[str]:
    try:
        from georest.cloud import stac
        return [str(n) for n in stac.catalogs(index=False)["name"]]
    except Exception:  # noqa: BLE001
        return []


def _as_row(ref: Any) -> Any:
    """A JSON object string as a dict; a ``catalog/collection[/item]`` string
    naming a known catalog as a STAC row; anything else unchanged."""
    if isinstance(ref, str):
        s = ref.strip()
        if s.startswith("{"):
            try:
                return json.loads(s)
            except ValueError:
                return ref
        parts = s.split("/")
        if "://" not in s and 2 <= len(parts) <= 3 and not os.path.exists(s) and all(parts):
            if parts[0] in _catalog_names():
                row = {"catalog": parts[0], "collection": parts[1]}
                row["id"] = parts[2] if len(parts) == 3 else parts[1]
                return row
    if hasattr(ref, "to_dict") and not isinstance(ref, dict):
        return ref.to_dict()
    return ref


def _inspect(ref: Any, allow_local: bool) -> dict:
    from georest.view._inputs import classify, is_stac
    if isinstance(ref, str):
        _check_catalog_name(ref)
    gate_ref(ref, allow_local)
    ref = _as_row(ref)
    if isinstance(ref, dict) and is_stac(ref):
        return _stac_row(ref, allow_local)
    if isinstance(ref, dict) and _is_catalog_row(ref):
        return _catalog_row(ref, allow_local)
    if isinstance(ref, dict) and (ref.get("url") or ref.get("data_url")):
        ref = ref.get("url") or ref.get("data_url")
    if not isinstance(ref, str):
        raise ValueError(f"cannot inspect a {type(ref).__name__}")
    _gate(ref, allow_local)
    kind, value = classify(ref)
    if kind in ("cog", "multidim"):
        if kind == "cog":
            from georest.cog import open_cog
            src = open_cog(value)
        else:
            from georest.multidim import open_multidim
            src = open_multidim(value)
        out = {"kind": kind, "title": os.path.basename(ref.rstrip("/")) or ref, "source": ref, "links": [ref]}
        out.update(_raster(src.describe(), ref, kind))
        out["how_to_use"] = _how(ref, f"georest.cog.open_cog({ref!r})" if kind == "cog"
                                 else f"georest.multidim.open_multidim({ref!r})")
        return out
    if kind == "vector":
        from georest.vector import open_vector
        i = open_vector(value).info()
        return {"kind": "vector", "title": i.get("name"), "source": ref, "links": [ref],
                "extent_4326": i.get("bounds"), "crs": i.get("crs"), "geometry_type": i.get("geometry_type"),
                "fields": i.get("fields"), "feature_count": i.get("count"),
                "how_to_use": _how(ref, f"georest.vector.read_vector({ref!r})")}
    if kind == "tilearchive":
        from georest.tilearchive import open_tiles
        t = open_tiles(value)
        i = t.info()
        return {"kind": "tilearchive", "title": i.get("name"), "source": ref, "links": [ref],
                "extent_4326": i.get("bounds"), "archive": i, "metadata": t.metadata(),
                "how_to_use": _how(ref, f"georest.tilearchive.open_tiles({ref!r})")}
    if kind == "esri":
        from georest.esri import services
        info = services.getLayerInfo(value)
        fields = {f.get("name"): f.get("type") for f in info.get("fields") or []}
        ext = info.get("extent") or {}
        return {"kind": "esri", "title": info.get("name") or info.get("serviceDescription"), "source": ref,
                "links": [ref], "description": info.get("description"), "geometry_type": info.get("geometryType"),
                "fields": fields or None, "extent_native": ext or None,
                "bands": info.get("bandCount"), "pixel_type": info.get("pixelType"),
                "how_to_use": _how(ref, f"georest.esri.services.queryFeatureService({ref!r}, where='1=1')")}
    return {"kind": kind, "title": ref, "source": ref, "links": [ref],
            "how_to_use": _how(ref, "georest.view.Map.addLayer(...)")}


def inspect_reference(ref: Any, *, allow_local: bool = False) -> dict:
    """Metadata for ``ref`` (see the module); an error dict when it cannot be read."""
    try:
        return _clean(_inspect(ref, allow_local))
    except Exception as exc:  # noqa: BLE001 - an agent gets an answer, never a traceback
        if isinstance(exc, UnknownName):
            return {"error": str(exc), "accepts": ACCEPTS, "did_you_mean": exc.did_you_mean}
        text = str(ref)
        choices = _catalog_names() if "/" in text and "://" not in text else []
        return {"error": f"{type(exc).__name__}: {exc}", "accepts": ACCEPTS,
                "did_you_mean": did_you_mean(text.split("/")[0], choices) if choices else []}
