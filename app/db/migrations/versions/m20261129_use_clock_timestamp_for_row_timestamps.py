"""Use clock_timestamp() for row timestamps.

now() is the start time of the current transaction, so every row inserted in
one transaction got the same created_at, and "newest first" ordering between
them was arbitrary. clock_timestamp() is the time of the insert itself.

Only column defaults change; existing rows keep their values.

Revision ID: 56ec8ae30f37
Revises: 8d372d3aaaa4
Create Date: 2026-11-29 08:43:59.242724
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "56ec8ae30f37"
down_revision: str | Sequence[str] | None = "8d372d3aaaa4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP_COLUMNS = [
    ("users", "created_at"),
    ("snippets", "created_at"),
    ("snippets", "updated_at"),
    ("share_links", "created_at"),
    ("refresh_tokens", "created_at"),
]


def upgrade() -> None:
    for table, column in TIMESTAMP_COLUMNS:
        op.alter_column(table, column, server_default=sa.text("clock_timestamp()"))


def downgrade() -> None:
    for table, column in TIMESTAMP_COLUMNS:
        op.alter_column(table, column, server_default=sa.text("now()"))
