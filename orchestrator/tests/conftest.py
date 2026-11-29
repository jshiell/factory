import pytest

from gitutil import git


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "init")
    return repo


class SecretiveHarness:
    """A registered harness that only declares a secret the factory must strip and redact."""

    secret_env = ("FAKE_AGENT_KEY",)


@pytest.fixture
def secretive_harness(monkeypatch):
    """Registers `SecretiveHarness`; returns its secret's name."""
    from factory.harness import HARNESSES

    monkeypatch.setitem(HARNESSES, "secretive", SecretiveHarness())
    return "FAKE_AGENT_KEY"
