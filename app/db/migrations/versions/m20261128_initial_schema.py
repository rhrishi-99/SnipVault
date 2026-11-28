"""Initial schema: users, snippets, tags, share links, refresh tokens.

Revision ID: 8d372d3aaaa4
Revises:
Create Date: 2026-11-28 22:57:31.847723
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8d372d3aaaa4"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tags",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.CheckConstraint("name ~ '^[a-z0-9-]{1,32}$'", name=op.f("ck_tags_name_format")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tags")),
        sa.UniqueConstraint("name", name=op.f("uq_tags_name")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "refresh_tokens",
        sa.Column("jti", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_refresh_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("jti", name=op.f("pk_refresh_tokens")),
    )
    op.create_index("ix_refresh_tokens_expires_at", "refresh_tokens", ["expires_at"], unique=False)
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"], unique=False)
    op.create_table(
        "snippets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=32), nullable=False),
        sa.Column(
            "visibility",
            sa.Enum(
                "private",
                "public",
                name="visibility",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default="private",
            nullable=False,
        ),
        sa.Column("views", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "language ~ '^[a-z0-9][a-z0-9+#._-]{0,31}$'", name=op.f("ck_snippets_language_format")
        ),
        sa.CheckConstraint("char_length(title) >= 1", name=op.f("ck_snippets_title_not_empty")),
        sa.CheckConstraint("octet_length(code) <= 102400", name=op.f("ck_snippets_code_max_size")),
        sa.CheckConstraint("views >= 0", name=op.f("ck_snippets_views_non_negative")),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_snippets_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_snippets")),
    )
    op.create_index(
        "ix_snippets_owner_id_created_at_id",
        "snippets",
        ["owner_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_snippets_owner_id_language_created_at_id",
        "snippets",
        ["owner_id", "language", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_snippets_public_created_at_id",
        "snippets",
        ["created_at", "id"],
        unique=False,
        postgresql_where=sa.text("visibility = 'public'"),
    )
    op.create_table(
        "share_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("snippet_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_share_links_expires_after_creation")
        ),
        sa.ForeignKeyConstraint(
            ["snippet_id"],
            ["snippets.id"],
            name=op.f("fk_share_links_snippet_id_snippets"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_share_links")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_share_links_token_hash")),
    )
    op.create_index("ix_share_links_expires_at", "share_links", ["expires_at"], unique=False)
    op.create_index("ix_share_links_snippet_id", "share_links", ["snippet_id"], unique=False)
    op.create_table(
        "snippet_tags",
        sa.Column("snippet_id", sa.Uuid(), nullable=False),
        sa.Column("tag_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snippet_id"],
            ["snippets.id"],
            name=op.f("fk_snippet_tags_snippet_id_snippets"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tag_id"], ["tags.id"], name=op.f("fk_snippet_tags_tag_id_tags"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("snippet_id", "tag_id", name=op.f("pk_snippet_tags")),
    )
    op.create_index(
        "ix_snippet_tags_tag_id_snippet_id", "snippet_tags", ["tag_id", "snippet_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_snippet_tags_tag_id_snippet_id", table_name="snippet_tags")
    op.drop_table("snippet_tags")
    op.drop_index("ix_share_links_snippet_id", table_name="share_links")
    op.drop_index("ix_share_links_expires_at", table_name="share_links")
    op.drop_table("share_links")
    op.drop_index(
        "ix_snippets_public_created_at_id",
        table_name="snippets",
        postgresql_where=sa.text("visibility = 'public'"),
    )
    op.drop_index("ix_snippets_owner_id_language_created_at_id", table_name="snippets")
    op.drop_index("ix_snippets_owner_id_created_at_id", table_name="snippets")
    op.drop_table("snippets")
    op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
    op.drop_index("ix_refresh_tokens_expires_at", table_name="refresh_tokens")
    op.drop_table("refresh_tokens")
    op.drop_table("users")
    op.drop_table("tags")
