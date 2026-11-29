"""Cursor-based ("keyset") pagination, newest first.

Pages are ordered by ``(created_at DESC, id DESC)``; the ``id`` breaks ties
between rows with the same timestamp, so the order is total and stable. The
cursor names the last row of the previous page, and the next page is
``WHERE (created_at, id) < (cursor.created_at, cursor.id)``.

Unlike ``OFFSET``, this costs the same on page 1,000 as on page 1 (an index
seek, not a scan past every skipped row), and it doesn't skip or repeat rows
when new ones are inserted between requests.

Cursors are opaque to clients: URL-safe base64 of a small JSON object.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, tuple_

from app.core.errors import BadRequestError
from app.db.models import Snippet


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None
    """Pass back as ``cursor`` to get the next page; None on the last page."""


@dataclass(frozen=True, slots=True)
class Cursor:
    created_at: datetime
    id: uuid.UUID


def encode_cursor(snippet: Snippet) -> str:
    """Opaque cursor pointing just after ``snippet``."""
    raw = json.dumps({"t": snippet.created_at.isoformat(), "id": str(snippet.id)})
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> Cursor:
    """Parse a cursor produced by ``encode_cursor``.

    Raises:
        BadRequestError: If the cursor is malformed.
    """
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
        created_at = datetime.fromisoformat(data["t"])
        if created_at.tzinfo is None:
            raise ValueError("naive timestamp")
        return Cursor(created_at=created_at, id=uuid.UUID(data["id"]))
    except (binascii.Error, UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
        raise BadRequestError("Invalid cursor") from exc


def newest_first_page(
    statement: Select[Snippet], cursor: str | None, limit: int
) -> Select[Snippet]:
    """Apply keyset ordering, the cursor condition, and ``limit + 1`` to a query.

    Fetching one extra row tells ``build_page`` whether another page exists,
    without a separate COUNT query.
    """
    if cursor is not None:
        position = decode_cursor(cursor)
        statement = statement.where(
            tuple_(Snippet.created_at, Snippet.id) < tuple_(position.created_at, position.id)
        )
    return statement.order_by(Snippet.created_at.desc(), Snippet.id.desc()).limit(limit + 1)


def build_page(rows: list[Snippet], limit: int) -> Page[Snippet]:
    """Turn the ``limit + 1`` rows from ``newest_first_page`` into a page."""
    if len(rows) <= limit:
        return Page(items=rows, next_cursor=None)
    items = rows[:limit]
    return Page(items=items, next_cursor=encode_cursor(items[-1]))
