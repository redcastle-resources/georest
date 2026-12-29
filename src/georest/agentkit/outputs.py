"""The files an agent's tools write, and a preview of each for the agent:
images inline, tables and text whole, HTML as its title and a screenshot.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import base64
import html as _html
import os
import pathlib
import re

from .suggest import did_you_mean

_IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
           ".webp": "image/webp"}
_TEXT = {".json", ".txt", ".md", ".geojson", ".csvt", ".log", ".py", ".js", ".xml", ".yaml", ".yml"}


def output_dir() -> pathlib.Path:
    """Where tools write their outputs: ``GEOREST_OUTPUT_DIR``, else georest's
    user data folder. Created when missing."""
    env = os.environ.get("GEOREST_OUTPUT_DIR")
    if env:
        path = pathlib.Path(env)
    else:
        import platformdirs
        path = pathlib.Path(platformdirs.user_data_dir("georest")) / "outputs"
    path.mkdir(parents=True, exist_ok=True)
    return path


_NO_PLAYWRIGHT = "A screenshot needs Playwright with Chromium (pip install playwright; playwright install chromium)."


def _shoot(path: pathlib.Path) -> bytes:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 800})
        page.goto(path.resolve().as_uri())
        page.wait_for_timeout(3000)
        shot = page.screenshot()
        browser.close()
        return shot


def _screenshot(path: pathlib.Path) -> tuple[bytes | None, str | None]:
    """(png, None), or (None, why not). Run in its own thread: Playwright's
    sync API refuses a thread with a running event loop, which is where an
    MCP server calls its tools."""
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return None, _NO_PLAYWRIGHT
    import concurrent.futures
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(_shoot, path).result(timeout=120), None
    except Exception as exc:  # noqa: BLE001 - the note says why
        return None, f"No screenshot: {type(exc).__name__}: {exc}. {_NO_PLAYWRIGHT}"


def read_output(name: str, base: pathlib.Path | None = None) -> dict:
    """A preview of output file ``name`` (its base name only, in ``base`` or
    :func:`output_dir`): ``{"type": "image" | "table" | "text" | "html", ...}``,
    or ``{"error", "did_you_mean"}``."""
    base = pathlib.Path(base) if base is not None else output_dir()
    safe = os.path.basename(str(name))
    path = base / safe
    if not safe or not path.is_file():
        files = sorted(p.name for p in base.iterdir() if p.is_file()) if base.is_dir() else []
        return {"error": f"no output named {safe!r} in {base}", "did_you_mean": did_you_mean(safe, files),
                "files": files}
    ext = path.suffix.lower()
    if ext in _IMAGES:
        return {"type": "image", "name": safe, "mime": _IMAGES[ext],
                "data_b64": base64.b64encode(path.read_bytes()).decode("ascii")}
    if ext in (".csv", ".parquet", ".tsv"):
        import pandas as pd
        if ext == ".parquet":
            df = pd.read_parquet(path)
        else:
            df = pd.read_csv(path, sep="\t" if ext == ".tsv" else ",")
        rows = df.astype(object).where(df.notna(), None).to_dict(orient="records")
        return {"type": "table", "name": safe, "columns": {str(c): str(t) for c, t in df.dtypes.items()},
                "row_count": len(df), "rows": rows}
    if ext in (".html", ".htm"):
        text = path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
        shot, why = _screenshot(path)
        return {"type": "html", "name": safe, "title": _html.unescape(m.group(1).strip()) if m else None,
                "path": str(path), "screenshot_b64": base64.b64encode(shot).decode("ascii") if shot else None,
                "note": why}
    if ext in _TEXT:
        return {"type": "text", "name": safe, "text": path.read_text(encoding="utf-8", errors="replace")}
    return {"type": "file", "name": safe, "path": str(path), "bytes": path.stat().st_size}
