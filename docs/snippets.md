# Snippets

## Endpoints

| Method | Path | Auth | Does |
|---|---|---|---|
| `POST` | `/v1/snippets` | required | Create; `201` with the snippet |
| `GET` | `/v1/snippets` | required | Your snippets, newest first; `?tag=`, `?language=`, `?cursor=`, `?limit=` |
| `GET` | `/v1/snippets/{id}` | optional | One snippet with its code; counts a view |
| `PATCH` | `/v1/snippets/{id}` | owner | Partial update; `tags` replaces the set |
| `DELETE` | `/v1/snippets/{id}` | owner | `204`; also removes its tag links and share links |
| `GET` | `/v1/public/snippets` | none | Public feed, newest first; `?cursor=`, `?limit=` |

Lists return summaries (no `code`) to keep pages small; fetch one snippet for its code.

## Who sees what

| Caller | Private snippet | Public snippet |
|---|---|---|
| Owner | read, change, delete | read, change, delete |
| Another user | `404` (it "doesn't exist") | read; change/delete → `403` |
| Anonymous | `404` | read |

Private snippets answer `404`, not `403`, so their existence isn't revealed. A request with
a **bad** token is a `401`, never silently treated as anonymous.

## Input normalization

Titles are trimmed; languages and tags are lowercased; duplicate tags are dropped (first
occurrence wins). Limits are in [project_description.md](../project_description.md#limits);
the code limit counts UTF-8 bytes, not characters.

## Pagination

Cursor-based (keyset), ordered by `(created_at DESC, id DESC)`:

```json
{"items": [...], "next_cursor": "eyJ0Ijog..."}
```

Pass `next_cursor` back as `?cursor=` for the next page; it's `null` on the last page.

- **Constant cost per page**: the next page is `WHERE (created_at, id) < (cursor)`, an index
  seek. `OFFSET 10000` would read and discard 10,000 rows first.
- **No skipped or repeated rows** when snippets are added between requests.
- **Stable under timestamp ties**: `id` breaks ties, so every row appears exactly once
  (tested by forcing several rows to share a timestamp).
- Row timestamps come from `clock_timestamp()`, not `now()`: `now()` is the transaction's start
  time, which would give every row inserted in one transaction the same `created_at`.

Cursors are opaque (base64 JSON); a malformed one is a `400`.

## View counts

`GET /v1/snippets/{id}` runs one statement:

```sql
UPDATE snippets SET views = views + 1
WHERE id = :id AND (visibility = 'public' OR owner_id = :viewer)
RETURNING id
```

The visibility check and the increment are atomic: concurrent views are never lost (a test
fires 25 simultaneous requests and expects exactly 25 more views), and callers who can't see
the snippet don't count. Every successful read counts, including the owner's.

## Tags

Tags live in their own table and are shared between snippets. New tags are created with
`INSERT ... ON CONFLICT DO NOTHING`, so two requests introducing the same tag at once both
succeed and get the same row. Deleting a snippet removes its links to tags, not the tags.

## Rate limits

Endpoints reachable without logging in (`GET /v1/snippets/{id}`, the public feed) share the
`public_read` limit: 120 per minute per client IP. Per-user limits on authenticated endpoints
come in milestone 7.
