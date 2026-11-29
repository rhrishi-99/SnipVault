"""A trie (prefix tree): a string-keyed mapping that answers "which keys start with ...?".

Each node stands for one prefix, and its children extend that prefix by one
character. Finding every key that starts with ``prefix`` means walking
``len(prefix)`` nodes and then reading that node's subtree, instead of
scanning every key. That's what makes it suitable for autocomplete.

``Trie`` is a full ``MutableMapping[str, V]``: it supports ``t[k] = v``,
``t[k]``, ``del t[k]``, ``in``, ``len``, iteration (in sorted key order), and
everything ``MutableMapping`` derives from those (``get``, ``pop``,
``update``, ``items``, ...). Keys are used exactly as given; callers decide on
normalization such as lowercasing.

Example:
    >>> t = Trie[int]()
    >>> t.update({"tea": 1, "ten": 2, "to": 3, "inn": 4})
    >>> list(t.items_with_prefix("te"))
    [('tea', 1), ('ten', 2)]
    >>> list(t.items_with_prefix("t", limit=2))
    [('tea', 1), ('ten', 2)]
    >>> t.has_prefix("i"), t.has_prefix("x")
    (True, False)

Not thread-safe; asyncio code on one event loop needs no locking.
"""

from __future__ import annotations

from collections.abc import Iterator, MutableMapping


class _Node[V]:
    __slots__ = ("children", "has_value", "value")

    def __init__(self) -> None:
        self.children: dict[str, _Node[V]] = {}
        # A separate flag, because None (or any V) is a legitimate stored value.
        self.has_value = False
        self.value: V | None = None


class Trie[V](MutableMapping[str, V]):
    """A mapping from strings to values with efficient prefix queries.

    In the complexity notes, ``L`` is the length of the key or prefix, ``S`` the
    number of nodes in the subtree below the prefix, ``k`` the number of items
    returned, and ``a`` the alphabet size (distinct characters per node).
    """

    __slots__ = ("_root", "_size")

    def __init__(self) -> None:
        """Create an empty trie.

        Complexity:
            O(1) time, O(1) space.
        """
        self._root: _Node[V] = _Node()
        self._size = 0

    def __setitem__(self, key: str, value: V) -> None:
        """Insert or replace ``key``.

        Complexity:
            O(L) time; O(L) space for new nodes in the worst case.
        """
        node = self._root
        for char in key:
            child = node.children.get(char)
            if child is None:
                child = node.children[char] = _Node()
            node = child
        if not node.has_value:
            self._size += 1
        node.has_value = True
        node.value = value

    def __getitem__(self, key: str) -> V:
        """Value stored at ``key``.

        Raises:
            KeyError: If ``key`` isn't stored.

        Complexity:
            O(L) time, O(1) space.
        """
        node = self._find(key)
        if node is None or not node.has_value:
            raise KeyError(key)
        return node.value  # type: ignore[return-value]  # has_value guarantees it was set to a V

    def __delitem__(self, key: str) -> None:
        """Remove ``key``, pruning nodes that no longer lead to any key.

        Raises:
            KeyError: If ``key`` isn't stored.

        Complexity:
            O(L) time, O(L) space for the path walked.
        """
        path: list[tuple[_Node[V], str]] = []  # (parent, char leading to child)
        node = self._root
        for char in key:
            child = node.children.get(char)
            if child is None:
                raise KeyError(key)
            path.append((node, char))
            node = child
        if not node.has_value:
            raise KeyError(key)
        node.has_value = False
        node.value = None
        self._size -= 1
        # Walk back up, removing nodes that now hold no key and lead to none.
        for parent, char in reversed(path):
            child = parent.children[char]
            if child.has_value or child.children:
                break
            del parent.children[char]

    def __len__(self) -> int:
        """Number of keys stored.

        Complexity:
            O(1) time, O(1) space.
        """
        return self._size

    def __iter__(self) -> Iterator[str]:
        """All keys, in sorted order.

        Complexity:
            O(N · a log a) time to exhaust (N = total nodes), O(depth · a) space.
        """
        for key, _ in self.items_with_prefix(""):
            yield key

    def __contains__(self, key: object) -> bool:
        """Whether ``key`` is stored (a prefix of a stored key doesn't count).

        Complexity:
            O(L) time, O(1) space.
        """
        if not isinstance(key, str):
            return False
        node = self._find(key)
        return node is not None and node.has_value

    def has_prefix(self, prefix: str) -> bool:
        """Whether any stored key starts with ``prefix``.

        Complexity:
            O(L) time, O(1) space.
        """
        node = self._find(prefix)
        # Pruning guarantees every remaining node leads to at least one key.
        return node is not None and (node.has_value or bool(node.children))

    def items_with_prefix(self, prefix: str, limit: int | None = None) -> Iterator[tuple[str, V]]:
        """``(key, value)`` pairs whose key starts with ``prefix``, in sorted key order.

        The traversal is lazy and stops after ``limit`` items, so asking for the
        first 10 completions of a common prefix doesn't walk its whole subtree.

        Args:
            prefix: Required start of every returned key; ``""`` matches all.
            limit: Maximum number of items; None for no limit.

        Raises:
            ValueError: If ``limit`` is negative.

        Complexity:
            O(L + S · a log a) time to exhaust; with a limit, O(L + k · (depth + a log a))
            in the typical case. O(depth · a) space for the traversal stack.
        """
        if limit is not None and limit < 0:
            raise ValueError(f"limit must be non-negative, got {limit!r}")
        start = self._find(prefix)
        if start is None or limit == 0:
            return
        emitted = 0
        # Iterative depth-first search; children are pushed in reverse sorted
        # order so they pop in sorted order. No recursion, so key length isn't
        # bounded by Python's recursion limit.
        stack: list[tuple[str, _Node[V]]] = [(prefix, start)]
        while stack:
            key, node = stack.pop()
            if node.has_value:
                yield key, node.value  # type: ignore[misc]  # has_value guarantees a V
                emitted += 1
                if emitted == limit:
                    return
            for char in sorted(node.children, reverse=True):
                stack.append((key + char, node.children[char]))

    def _find(self, prefix: str) -> _Node[V] | None:
        node = self._root
        for char in prefix:
            child = node.children.get(char)
            if child is None:
                return None
            node = child
        return node
