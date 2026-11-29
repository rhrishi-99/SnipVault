from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from app.ds.trie import Trie, _Node

# A tiny alphabet makes shared prefixes (the interesting case) very likely.
keys = st.text(alphabet="abc", max_size=6)


def dead_nodes(trie: Trie[Any]) -> int:
    """Nodes that hold no key and lead to none; pruning must keep this at zero."""
    count, stack = 0, [trie._root]
    while stack:
        node: _Node[Any] = stack.pop()
        stack.extend(node.children.values())
        if node is not trie._root and not node.has_value and not node.children:
            count += 1
    return count


# ------------------------------------------------------------------ examples


def test_behaves_like_a_mapping() -> None:
    trie = Trie[int]()
    trie["tea"] = 1
    trie["ten"] = 2
    trie["tea"] = 3  # replace

    assert len(trie) == 2
    assert trie["tea"] == 3
    assert trie.get("te") is None  # a prefix isn't a key
    assert "ten" in trie
    assert "te" not in trie
    assert 42 not in trie  # non-string keys are simply absent
    assert dict(trie) == {"tea": 3, "ten": 2}


def test_iterates_in_sorted_order() -> None:
    trie = Trie[None]()
    for key in ["to", "a", "tea", "", "ten", "in", "inn"]:
        trie[key] = None

    assert list(trie) == ["", "a", "in", "inn", "tea", "ten", "to"]


def test_items_with_prefix_respects_limit_and_order() -> None:
    trie = Trie[int]()
    trie.update({"car": 1, "cart": 2, "carbon": 3, "cat": 4, "dog": 5})

    assert list(trie.items_with_prefix("car")) == [("car", 1), ("carbon", 3), ("cart", 2)]
    assert list(trie.items_with_prefix("ca", limit=2)) == [("car", 1), ("carbon", 3)]
    assert list(trie.items_with_prefix("ca", limit=0)) == []
    assert list(trie.items_with_prefix("x")) == []


def test_negative_limit_is_rejected() -> None:
    with pytest.raises(ValueError, match="limit"):
        list(Trie[int]().items_with_prefix("", limit=-1))


def test_items_with_prefix_is_lazy() -> None:
    trie = Trie[int]()
    trie.update({f"key{i:03}": i for i in range(1000)})

    completions = trie.items_with_prefix("key")

    assert next(completions) == ("key000", 0)  # produced without walking all 1,000 keys


def test_none_is_a_storable_value() -> None:
    trie = Trie[None]()
    trie["k"] = None

    assert "k" in trie
    assert trie["k"] is None
    assert list(trie.items_with_prefix("k")) == [("k", None)]


def test_empty_string_is_a_valid_key() -> None:
    trie = Trie[int]()
    trie[""] = 7

    assert trie[""] == 7
    assert trie.has_prefix("")
    del trie[""]
    assert not trie.has_prefix("")


def test_delete_prunes_branches_but_keeps_shared_prefixes() -> None:
    trie = Trie[int]()
    trie.update({"team": 1, "tea": 2})

    del trie["team"]

    assert dict(trie) == {"tea": 2}
    assert not trie.has_prefix("team")
    assert trie.has_prefix("te")
    assert dead_nodes(trie) == 0


@pytest.mark.parametrize("missing", ["x", "te", "teapot", ""])
def test_missing_keys_raise_key_error(missing: str) -> None:
    trie = Trie[int]()
    trie["tea"] = 1

    with pytest.raises(KeyError):
        trie[missing]
    with pytest.raises(KeyError):
        del trie[missing]
    assert dict(trie) == {"tea": 1}


def test_very_long_keys_do_not_hit_the_recursion_limit() -> None:
    trie = Trie[int]()
    key = "x" * 5000

    trie[key] = 1

    assert list(trie.items_with_prefix("x" * 4999)) == [(key, 1)]


def test_mutable_mapping_helpers_work() -> None:
    trie = Trie[int]()
    trie.update(a=1, ab=2)

    assert trie.pop("a") == 1
    assert trie.setdefault("abc", 3) == 3
    assert sorted(trie.items()) == [("ab", 2), ("abc", 3)]


# ------------------------------------------------------------------ properties


@given(st.dictionaries(keys, st.integers()), keys)
def test_prefix_query_matches_brute_force(data: dict[str, int], prefix: str) -> None:
    trie = Trie[int]()
    trie.update(data)

    expected = sorted((k, v) for k, v in data.items() if k.startswith(prefix))

    assert list(trie.items_with_prefix(prefix)) == expected
    assert trie.has_prefix(prefix) == bool(expected)


@given(st.dictionaries(keys, st.integers()), keys, st.integers(0, 10))
def test_limited_query_is_a_prefix_of_the_full_answer(
    data: dict[str, int], prefix: str, limit: int
) -> None:
    trie = Trie[int]()
    trie.update(data)

    full = list(trie.items_with_prefix(prefix))

    assert list(trie.items_with_prefix(prefix, limit=limit)) == full[:limit]


class TrieAgainstDict(RuleBasedStateMachine):
    """Random sequences of inserts and deletes; the trie must always equal a dict."""

    def __init__(self) -> None:
        super().__init__()
        self.trie = Trie[int]()
        self.model: dict[str, int] = {}

    @rule(key=keys, value=st.integers())
    def insert(self, key: str, value: int) -> None:
        self.trie[key] = value
        self.model[key] = value

    @rule(key=keys)
    def delete(self, key: str) -> None:
        if key in self.model:
            del self.trie[key]
            del self.model[key]
        else:
            with pytest.raises(KeyError):
                del self.trie[key]

    @rule(prefix=keys)
    def query(self, prefix: str) -> None:
        expected = sorted((k, v) for k, v in self.model.items() if k.startswith(prefix))
        assert list(self.trie.items_with_prefix(prefix)) == expected

    @invariant()
    def same_contents(self) -> None:
        assert len(self.trie) == len(self.model)
        assert list(self.trie) == sorted(self.model)

    @invariant()
    def no_dead_nodes(self) -> None:
        assert dead_nodes(self.trie) == 0


TestTrieAgainstDict = TrieAgainstDict.TestCase
TestTrieAgainstDict.settings = settings(max_examples=60, stateful_step_count=40, deadline=None)
