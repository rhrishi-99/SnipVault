# Data structures

Three hand-written structures in `app/ds/`, pure Python with no dependencies and no I/O.
Each public method documents its time and space complexity, and coverage (line and
branch) is 100%.

| Module | What | Used for |
|---|---|---|
| `token_bucket.py` | Token bucket + keyed limiter (bounded memory) | Rate limiting; see [rate-limiting.md](rate-limiting.md) |
| `trie.py` | Prefix tree, a full `MutableMapping[str, V]` | Autocomplete (milestone 7) |
| `lru.py` | Least-recently-used cache with optional TTL | In-process cache in front of Redis (milestone 7) |

## Trie

Each node is one prefix; finding every key under `prefix` walks `len(prefix)` nodes and then
only that subtree, instead of scanning every key.

| Operation | Time |
|---|---|
| insert, lookup, `in`, `has_prefix` | O(L), L = key length |
| delete (with pruning) | O(L) |
| `items_with_prefix(p, limit=k)` | O(L + k·(depth + a log a)) typical, lazy |

- **Sorted, lazy results.** `items_with_prefix` is a generator doing an iterative depth-first
  walk with children visited in sorted order, so results come out alphabetically and asking
  for the first 10 stops after 10.
- **No recursion**, so a 5,000-character key works (tested).
- **Pruning on delete.** Removing a key also removes nodes that no longer lead to any key, so
  memory tracks the current contents, and `has_prefix` can answer in O(L) because every
  remaining node is guaranteed to lead somewhere.
- `None` is a valid value (nodes have a separate "holds a value" flag).

## LRU cache

A hash map from key to node, plus a doubly linked list ordered from least to most recently
used. The map finds a node in O(1); relinking its neighbours moves or removes it in O(1).
Sentinel head and tail nodes remove every "empty list" and "first/last node" special case.

| Operation | Time |
|---|---|
| `get` (moves to most recent) | O(1) |
| `put` (may evict the least recent) | O(1) |
| `pop` (invalidate) | O(1) |

- **TTL**: with `ttl`, entries expire that many seconds after being written (overwriting
  resets it). Expired entries are removed lazily, on lookup. Expiry is inclusive: an entry is
  gone *at* `written + ttl`.
- **Time is passed in** (`now`), as with the token bucket, so tests control the clock.
- **Statistics** (hits, misses, evictions, expirations) for metrics.
- `get(key, now, default=...)` lets callers tell "cached `None`" from "not cached".

## How they're tested

Example tests cover edge cases (empty keys, `None` values, capacity 1, expiry boundary,
invalid configuration). The core guarantee comes from **stateful property tests**: Hypothesis
generates random sequences of operations, applies each to the real structure *and* to a
trivially correct reference model (a `dict` for the trie, a plain list for the LRU), and
checks after every step that they agree, along with structural invariants (no dead trie
nodes; LRU links identical walked forwards and backwards).

**Do the tests catch real bugs?** Checked by injecting bugs and confirming the tests fail:

| Injected bug | Caught |
|---|---|
| LRU `get` doesn't refresh recency | yes |
| LRU TTL boundary off by one (`>` instead of `>=`) | yes, after adding a rule that jumps the clock to exactly an expiry instant (random steps rarely landed there) |
| Trie children not visited in sorted order | yes |
| Trie delete doesn't prune dead branches | yes |
