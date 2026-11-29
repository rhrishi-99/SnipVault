"""Database tables. See the data model in ``project_description.md``.

Limits from the spec are enforced twice: by Pydantic at the API edge (friendly
422s) and by CHECK constraints here (so no code path can store bad data).

Relationships use ``lazy="raise"``: with async sessions an accidental lazy load
would fail anyway, so queries must load related rows explicitly
(``selectinload``), and forgetting to is an immediate, obvious error.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.domain import CODE_MAX_BYTES, LANGUAGE_PATTERN, TAG_PATTERN, Visibility
from app.db.base import Base

__all__ = [
    "CODE_MAX_BYTES",
    "Base",
    "RefreshToken",
    "ShareLink",
    "Snippet",
    "Tag",
    "User",
    "Visibility",
    "snippet_tags",
]


def _created_at() -> Mapped[datetime]:
    # clock_timestamp(), not now(): now() is the *transaction's* start time, so
    # rows inserted in one transaction would share a timestamp and "newest first"
    # ordering between them would be arbitrary.
    return mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False
    )


snippet_tags = Table(
    "snippet_tags",
    Base.metadata,
    Column("snippet_id", ForeignKey("snippets.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    # The primary key (snippet_id, tag_id) serves "tags of a snippet";
    # this serves "snippets with a tag".
    Index("ix_snippet_tags_tag_id_snippet_id", "tag_id", "snippet_id"),
)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = _created_at()

    # Deleting a user deletes their snippets. "delete" cascades to snippets already
    # loaded in the session (the default would set their owner_id to NULL);
    # passive_deletes leaves unloaded ones to the database's ON DELETE CASCADE.
    snippets: Mapped[list[Snippet]] = relationship(
        back_populates="owner", lazy="raise", cascade="all, delete-orphan", passive_deletes=True
    )


class Snippet(Base):
    __tablename__ = "snippets"
    __table_args__ = (
        CheckConstraint("char_length(title) >= 1", name="title_not_empty"),
        CheckConstraint(f"octet_length(code) <= {CODE_MAX_BYTES}", name="code_max_size"),
        CheckConstraint(f"language ~ '{LANGUAGE_PATTERN}'", name="language_format"),
        CheckConstraint("views >= 0", name="views_non_negative"),
        # Owner's list, newest first, with cursor (created_at, id).
        Index("ix_snippets_owner_id_created_at_id", "owner_id", "created_at", "id"),
        # Owner's list filtered by language.
        Index(
            "ix_snippets_owner_id_language_created_at_id",
            "owner_id",
            "language",
            "created_at",
            "id",
        ),
        # Public feed. Partial index: only public rows, so it stays small.
        Index(
            "ix_snippets_public_created_at_id",
            "created_at",
            "id",
            postgresql_where=text("visibility = 'public'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(String(2000))
    code: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(32))
    visibility: Mapped[Visibility] = mapped_column(
        Enum(
            Visibility,
            name="visibility",
            native_enum=False,  # VARCHAR + CHECK: easier to evolve than a Postgres ENUM type
            create_constraint=True,
            length=16,
            values_callable=lambda members: [m.value for m in members],
        ),
        default=Visibility.PRIVATE,
        server_default=Visibility.PRIVATE.value,
    )
    views: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = _created_at()
    # Deliberately no `onupdate`: SQLAlchemy applies it to *every* UPDATE of the
    # table, including the view counter's `views = views + 1`, so reading a
    # snippet would change its "last edited" time. update_snippet sets it explicitly.
    # The snippet cache relies on this: updated_at is the content's version.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )

    owner: Mapped[User] = relationship(back_populates="snippets", lazy="raise")
    # passive_deletes: when a snippet is deleted, the database's ON DELETE CASCADE
    # removes its snippet_tags rows; the ORM doesn't load them just to delete them.
    tags: Mapped[list[Tag]] = relationship(
        secondary=snippet_tags, lazy="raise", passive_deletes=True
    )


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (CheckConstraint(f"name ~ '{TAG_PATTERN}'", name="name_format"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)


class ShareLink(Base):
    __tablename__ = "share_links"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        Index("ix_share_links_expires_at", "expires_at"),  # hourly purge job
        Index("ix_share_links_snippet_id", "snippet_id"),  # links of a snippet
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    snippet_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("snippets.id", ondelete="CASCADE"))
    # SHA-256 hex digest of the token; the raw token is shown to the owner once, never stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_user_id", "user_id"),  # revoke all of a user's tokens
        Index("ix_refresh_tokens_expires_at", "expires_at"),  # daily purge job
    )

    jti: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
