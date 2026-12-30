"""Shared SQLite repository definitions."""

from __future__ import annotations

import json

from tibot.domain.models import GeneratedSetup
from tibot.infrastructure.sql_loader import load_queries

SQL = load_queries()


class ConflictError(RuntimeError):
    """The requested state transition lost an optimistic concurrency race."""


def _setup_from_json(value: str | None) -> GeneratedSetup | None:
    return GeneratedSetup.from_dict(json.loads(value)) if value else None

