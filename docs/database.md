# Database

PostgreSQL 16, accessed through async SQLAlchemy 2.x (`asyncpg` driver). Schema changes go
through Alembic migrations in `app/db/migrations/versions/`.

## Tables

| Table | Holds | Notable constraints |
|---|---|---|
| `users` | accounts | `email` unique and stored lowercase |
| `snippets` | code snippets | title not empty, code ≤ 100 KB (bytes), language format, `views ≥ 0`, visibility `private`/`public` |
| `tags` | tag names, shared across snippets | `[a-z0-9-]{1,32}`, unique |
| `snippet_tags` | which snippet has which tag | primary key `(snippet_id, tag_id)` |
| `share_links` | expiring links to a snippet | stores only the token's SHA-256; expiry after creation |
| `refresh_tokens` | issued refresh tokens, for rotation and revocation | |

Deleting a user deletes their snippets; deleting a snippet deletes its tag links and share
links (`ON DELETE CASCADE`).

**Limits are enforced twice**: Pydantic validates requests at the API edge (clear 422
errors), and CHECK constraints guarantee no code path can store invalid data. Constraint
names follow a fixed convention (`ck_snippets_title_not_empty`, `uq_users_email`, ...), so
later migrations can alter or drop them reliably. The limits themselves live in
`app/core/domain.py`, shared by the Pydantic schemas and the models.

**Timestamps** default to `clock_timestamp()` (the time of the insert), not `now()` (the
start of the transaction), so rows inserted in one transaction still sort correctly.

## Indexes and the queries they serve

| Index | Query |
|---|---|
| `ix_snippets_owner_id_created_at_id` | a user's snippets, newest first, cursor `(created_at, id)` |
| `ix_snippets_owner_id_language_created_at_id` | the same, filtered by language |
| `ix_snippets_public_created_at_id` (partial: public rows only) | public feed |
| `ix_snippet_tags_tag_id_snippet_id` | snippets with a given tag |
| `ix_share_links_expires_at`, `ix_refresh_tokens_expires_at` | purge jobs |
| `ix_share_links_snippet_id`, `ix_refresh_tokens_user_id` | links of a snippet, tokens of a user |

## Sessions

`create_app()` builds one engine (with its connection pool) per app and stores it on
`app.state`. Routes take a session per request through the `get_session` dependency;
services decide when to commit. The pool is closed on shutdown.

Relationships are `lazy="raise"`: async SQLAlchemy can't lazy-load, so queries must load
related rows explicitly with `selectinload()`. Forgetting to is an immediate error instead of
a hidden extra query.

## Migration workflow

```bash
# after editing app/db/models.py
uv run alembic revision --autogenerate -m "add something"
# read the generated file; autogenerate misses renames and some type changes
uv run alembic upgrade head
uv run alembic downgrade -1        # check it reverses
```

New migration files are lint-fixed and formatted automatically (post-write hooks in
`alembic.ini`).

## Tests

Integration tests start a throwaway Postgres 16 with testcontainers (Docker must be
running) and build the schema by running the real migrations. Each test runs in a
transaction that is rolled back afterwards. Two tests guard the migrations themselves: one
fails if the models and migrations disagree, the other downgrades everything and upgrades
again.
