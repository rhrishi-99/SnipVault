# Caching and autocomplete

Redis holds only derived data (cached snippets, a change counter). Postgres is always the
source of truth, and the app keeps working, just slower, when Redis is down.

## Snippet cache: L1 → L2 → Postgres

`GET /v1/snippets/{id}` looks in two tiers before Postgres:

| Tier | Where | Size / lifetime | Shared? |
|---|---|---|---|
| **L1** | `LRUCache` in each API process (`app/ds/lru.py`) | 1,024 entries, 30 s | no |
| **L2** | Redis, key `snipvault:snippet:{id}` | 5 min | yes, all processes |

On an L2 hit the entry is copied into L1. On a miss in both, the snippet is loaded from
Postgres and written to both.

### Never stale: validated by version

Every view already runs one statement, to count the view and check visibility:

```sql
UPDATE snippets SET views = views + 1
WHERE id = :id AND (visibility = 'public' OR owner_id = :viewer)
RETURNING views, updated_at
```

`updated_at` changes on every edit and *only* on edits, so it's the content's version. A
cached entry is used only if its `updated_at` equals the value Postgres just returned. When
another process edits a snippet, this process's L1 copy simply stops matching and is
discarded on its next lookup, so there is no cross-process invalidation protocol to get wrong.
TTLs only bound memory. Writes also delete the entry from L1 and Redis, so old versions don't
sit in memory until they expire.

What a hit saves: a view drops from three queries (the UPDATE, the snippet, its tags) to one.
Measured locally: about 22 ms for a miss, 13 ms for an L1 hit.

Two properties the design depends on, each guarded by a test:
- **Visibility is checked before the cache**, in the UPDATE, so caching any snippet, private
  ones included, can't leak it.
- **Views don't change `updated_at`.** They did at first: the model's `onupdate` fired for the
  view counter's UPDATE too, which would have made every cached entry stale on every read.
  Found while designing this cache; fixed with a regression test.

## Autocomplete

`GET /v1/search/suggest?q=bin&limit=10` returns public titles and tags that start with `q`
(case-insensitive), alphabetically:

```json
{"suggestions": [{"text": "Binary search", "kind": "title"}, {"text": "binary-trees", "kind": "tag"}]}
```

Each process serves this from two in-memory tries (`app/ds/trie.py`), built from Postgres.
Matching is on the start of the whole title or tag ("bin" finds "Binary search"; "sea"
doesn't).

### Keeping every process's index fresh

- Any write that adds, changes, or removes a **public** snippet runs `INCR
  snipvault:search:version`. Private-only writes don't, so they never cause rebuilds.
- Before answering, a process reads that counter (at most every 5 s, configurable) and
  rebuilds its tries if it moved. An `asyncio.Lock` makes concurrent requests wait for one
  rebuild instead of each running their own, and the new tries are swapped in whole, so no
  request sees a half-built index.
- If Redis is unreachable, a process rebuilds every 60 s instead.

A rebuild reads every distinct public title and tag: O(public snippets). Fine at this scale;
at millions of snippets this would move to a dedicated search service.

## When Redis is down

Every Redis call goes through `tolerate_redis_errors` (`app/core/redis.py`), which logs a
warning, increments `snipvault_redis_errors_total{operation}`, and returns a fallback:

| Feature | Without Redis |
|---|---|
| Snippet cache | L1 only; L2 lookups count as misses |
| Invalidation on write | L1 only; other processes still never serve stale content (version check) |
| Autocomplete | correct within 60 s (timer-based rebuild) |

Timeouts are 0.5 s, so an unreachable Redis costs at most that per call, not a hung request.
A test runs create, view, edit, and autocomplete against a Redis address where nothing is
listening.

## Rate limits on authenticated endpoints

Endpoints that require a login are limited **per user** (`user_rate_limit` in
`app/api/deps.py`), not per IP: people sharing an office or carrier IP get separate budgets,
and an account can't escape its limit by changing networks.

| Limiter | Limit | Endpoints |
|---|---|---|
| `user_writes` | 60 / minute | create, update, delete snippet |
| `user_reads` | 300 / minute | list your snippets, `GET /v1/users/me` |
| `search` (per IP) | 120 / minute | `GET /v1/search/suggest` |
