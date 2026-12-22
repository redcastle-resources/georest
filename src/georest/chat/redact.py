"""Keep secrets out of what the chat prints and logs.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import logging
from typing import Iterable

MASK = "****"
#: shorter values are not masked: they would mask ordinary words
MIN_LENGTH = 6


class Redactor:
    """Replaces each known secret value (6 characters or more) with ``****``."""

    def __init__(self, values: Iterable[str] = ()):
        self.values: list[str] = []
        for v in values:
            self.add(v)

    def add(self, value) -> None:
        if value and len(str(value)) >= MIN_LENGTH and str(value) not in self.values:
            self.values.append(str(value))
            # longest first, so a secret containing another is masked whole
            self.values.sort(key=len, reverse=True)

    def redact(self, text) -> str:
        text = str(text)
        for v in self.values:
            text = text.replace(v, MASK)
        return text


def secrets_redactor(redactor: Redactor | None = None) -> Redactor:
    """``redactor`` (or a new one) holding every secret set now: the env
    variables and keychain entries in :data:`config.SECRETS`, and
    ``GOOGLE_API_KEY``. Call again after a sign-in to add the new key."""
    import os

    from . import config
    r = redactor if redactor is not None else Redactor()
    for name in config.SECRETS:
        r.add(config.get_secret(name)[0])
    r.add(os.environ.get("GOOGLE_API_KEY"))
    return r


_previous_factory = None


def install_log_filter(redactor: Redactor) -> None:
    """Mask secrets in every log record, from any logger, from now on."""
    global _previous_factory
    if _previous_factory is not None:
        uninstall_log_filter()
    _previous_factory = logging.getLogRecordFactory()
    base = _previous_factory

    def factory(*args, **kwargs):
        record = base(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a bad format string stays as it was
            return record
        masked = redactor.redact(message)
        if masked != message:
            record.msg, record.args = masked, ()
        return record

    logging.setLogRecordFactory(factory)


def uninstall_log_filter() -> None:
    global _previous_factory
    if _previous_factory is not None:
        logging.setLogRecordFactory(_previous_factory)
        _previous_factory = None
