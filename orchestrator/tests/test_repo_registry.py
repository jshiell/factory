import pytest

from factory.repos import RepoRegistry, UnknownRepo


def test_a_started_repo_is_found_by_name():
    registry = RepoRegistry({"proj": "context"}, {})

    assert registry.get("proj") == "context"
    assert registry.started_names == ("proj",)


def test_started_repos_are_listed_sorted():
    assert RepoRegistry({"b": 1, "a": 2}, {}).started_names == ("a", "b")


def test_a_skipped_repo_is_not_found_and_says_why():
    registry = RepoRegistry({}, {"busy": "locked by another factory"})

    with pytest.raises(UnknownRepo, match=r"busy.*locked by another factory"):
        registry.get("busy")
    assert registry.skipped == {"busy": "locked by another factory"}


def test_an_unknown_name_raises_naming_the_known_repos():
    with pytest.raises(UnknownRepo, match=r"nope.*known: a, b"):
        RepoRegistry({"a": 1, "b": 2}, {}).get("nope")


def test_an_empty_registry_is_valid():
    registry = RepoRegistry({}, {})

    assert registry.started_names == ()
    with pytest.raises(UnknownRepo, match="no repos"):
        registry.get("x")


def test_add_makes_a_new_repo_available():
    registry = RepoRegistry({"a": 1}, {})

    registry.add({"b": 2}, {})

    assert registry.get("b") == 2
    assert registry.started_names == ("a", "b")


def test_add_replaces_the_skipped_repos_with_the_new_reasons():
    registry = RepoRegistry({}, {"x": "old"})

    registry.add({}, {"y": "new"})

    assert registry.skipped == {"y": "new"}
    with pytest.raises(UnknownRepo, match=r"y.*new"):
        registry.get("y")


def test_add_drops_a_skipped_name_that_started():
    registry = RepoRegistry({}, {"x": "old"})

    registry.add({"x": 1}, {"x": "stale"})

    assert registry.get("x") == 1
    assert registry.skipped == {}


def test_add_never_removes_a_started_repo():
    registry = RepoRegistry({"a": 1}, {})

    registry.add({}, {})

    assert registry.get("a") == 1


def test_a_held_started_names_tuple_is_unaffected_by_add():
    registry = RepoRegistry({"a": 1}, {})
    before = registry.started_names

    registry.add({"b": 2}, {})

    assert before == ("a",)
