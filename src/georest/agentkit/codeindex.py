"""Look up georest's code without importing it: every public function, class
and method, with its signature and docstring, read from the source with ast.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import ast
import functools
import os
import re
from typing import Iterable

from .suggest import did_you_mean


def _signature(node) -> str:
    args = ast.unparse(node.args)
    ret = f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) is not None else ""
    return f"{node.name}({args}){ret}"


def _members(path: str, module: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=path)
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            out.append({"module": module, "name": node.name, "qualname": node.name, "kind": "function",
                        "signature": _signature(node), "doc": ast.get_docstring(node) or ""})
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            init = next((n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__init__"), None)
            sig = _signature(init).replace("__init__(self, ", f"{node.name}(").replace("__init__(self", f"{node.name}(") \
                if init else f"{node.name}()"
            out.append({"module": module, "name": node.name, "qualname": node.name, "kind": "class",
                        "signature": sig, "doc": ast.get_docstring(node) or ""})
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and not sub.name.startswith("_"):
                    out.append({"module": module, "name": sub.name, "qualname": f"{node.name}.{sub.name}",
                                "kind": "method", "signature": _signature(sub), "doc": ast.get_docstring(sub) or ""})
    return out


@functools.lru_cache(maxsize=4)
def index(packages: tuple = ("georest",)) -> tuple:
    """Every public member of ``packages`` (importable top-level names)."""
    import importlib.util
    rows = []
    for pkg in packages:
        spec = importlib.util.find_spec(pkg)
        if spec is None or not spec.submodule_search_locations:
            continue
        root = list(spec.submodule_search_locations)[0]
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(("_", ".")) or d == "__init__"]
            for fn in filenames:
                if not fn.endswith(".py") or fn.startswith("test"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fn), root)[:-3].replace(os.sep, ".")
                mod = pkg if rel == "__init__" else f"{pkg}.{rel[:-9] if rel.endswith('.__init__') else rel}"
                try:
                    rows.extend(_members(os.path.join(dirpath, fn), mod))
                except (SyntaxError, UnicodeDecodeError):
                    continue
    return tuple(rows)


def _first_paragraph(doc: str) -> str:
    return doc.strip().split("\n\n")[0].strip()


def search_code(query: str = "", name: str = "", module: str = "",
                packages: Iterable[str] = ("georest",)) -> dict:
    """``{"results": [...], "did_you_mean": [...]}``.

    - ``name``: members with that name (or ``Class.method``), full docstrings.
    - ``module``: every member of that module, first docstring paragraphs.
    - ``query``: members whose name, module or docstring has every word.
    """
    rows = index(tuple(packages))
    if name:
        hits = [r for r in rows if name in (r["name"], r["qualname"]) or r["qualname"].endswith("." + name)]
        hits = [r for r in hits if not module or r["module"].startswith(module)]
        return {"results": [dict(r) for r in hits],
                "did_you_mean": [] if hits else did_you_mean(name, {r["name"] for r in rows})}
    if module:
        hits = [dict(r, doc=_first_paragraph(r["doc"])) for r in rows if r["module"] == module]
        mods = sorted({r["module"] for r in rows})
        return {"results": hits, "did_you_mean": [] if hits else did_you_mean(module, mods),
                "submodules": [m for m in mods if m.startswith(module + ".")]}
    words = [w for w in re.split(r"\W+", query.lower()) if w]
    if not words:
        return {"results": [], "did_you_mean": [], "modules": sorted({r["module"] for r in rows})}
    scored = []
    for r in rows:
        hay = f"{r['module']} {r['qualname']} {r['doc']}".lower()
        if all(w in hay for w in words):
            score = sum(3 for w in words if w in r["qualname"].lower()) + sum(2 for w in words if w in r["module"])
            scored.append((-score, r["module"], r["qualname"], r))
    scored.sort(key=lambda t: t[:3])
    return {"results": [dict(r, doc=_first_paragraph(r["doc"])) for *_, r in scored], "did_you_mean": []}
