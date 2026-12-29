"""Close matches for a name a person or an agent typed: "did you mean".

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import difflib
from typing import Iterable


def did_you_mean(name: str, choices: Iterable[str], n: int = 3) -> list[str]:
    """Up to ``n`` of ``choices`` close to ``name``, best first, ignoring case."""
    choices = list(dict.fromkeys(str(c) for c in choices))
    by_lower = {}
    for c in choices:
        by_lower.setdefault(c.lower(), c)
    hits = difflib.get_close_matches(str(name).lower(), list(by_lower), n=n, cutoff=0.6)
    return [by_lower[h] for h in hits]


def unknown(kind: str, name: str, choices: Iterable[str]) -> str:
    """'unknown <kind> "<name>".' and either the close matches or every choice."""
    choices = list(dict.fromkeys(str(c) for c in choices))
    close = did_you_mean(name, choices)
    head = f'unknown {kind} "{name}".'
    if close:
        return head + " Did you mean " + " or ".join(f'"{c}"' for c in close) + "?"
    return head + " Choices: " + ", ".join(choices) + "."
