import pytest

import factory.cli as cli
from factory.cli import _load_repos


@pytest.fixture
def built(monkeypatch):
    names = []
    monkeypatch.delenv("FACTORY_HOME", raising=False)
    monkeypatch.setattr(cli, "build_context", lambda settings, name: names.append(name) or f"context {name}")
    return names


def make_repo(home, name):
    (home / name / "repo").mkdir(parents=True)


def test_every_repo_is_loaded_by_default(tmp_path, built):
    for name in ("a", "b"):
        make_repo(tmp_path, name)

    contexts, skipped = _load_repos(tmp_path)

    assert contexts == {"a": "context a", "b": "context b"} and skipped == {}


def test_a_skipped_name_is_not_built(tmp_path, built):
    for name in ("a", "b"):
        make_repo(tmp_path, name)

    contexts, _ = _load_repos(tmp_path, skip=frozenset({"a"}))

    assert contexts == {"b": "context b"} and built == ["b"]


def test_discovery_problems_are_still_reported_when_names_are_skipped(tmp_path, built):
    make_repo(tmp_path, "a")
    make_repo(tmp_path, "-bad")

    contexts, skipped = _load_repos(tmp_path, skip=frozenset({"a"}))

    assert contexts == {} and "-bad" in skipped
