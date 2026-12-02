import subprocess

import pytest

from factory.init_config import TEMPLATE
from factory.settings import SettingsError
from webclone import FakeGh
from webposts import same_origin_headers

pytest_plugins = ["webfixtures"]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "fh"))
    return tmp_path / "fh"


@pytest.fixture
def gh(client):
    client.app.state.clone_run = FakeGh()
    return client.app.state.clone_run


def clone(client, repository="owner/repo"):
    return client.post("/ui/repos/new", data={"repository": repository}, headers=same_origin_headers())


def test_a_clone_runs_gh_into_the_home_and_names_the_destination_and_the_restart(client, gh, home):
    response = clone(client)

    assert response.status_code == 200
    assert gh.calls[0] == ["gh", "repo", "clone", "github.com/owner/repo", str(home / "repo" / "repo"), "--no-upstream"]
    assert str(home / "repo" / "repo") in response.text
    assert "restart the server" in response.text.lower()


def test_a_clone_writes_the_global_template_when_none_exists_and_says_so(client, gh, home):
    response = clone(client)

    assert (home / "factory.toml").read_text() == TEMPLATE
    assert str(home / "factory.toml") in response.text
    assert "wrote the global configuration" in response.text.lower()


def test_an_existing_global_config_is_left_alone_and_not_claimed_written(client, gh, home):
    home.mkdir()
    (home / "factory.toml").write_text('model = "opus"\n')

    response = clone(client)

    assert (home / "factory.toml").read_text() == 'model = "opus"\n'
    assert "wrote the global configuration" not in response.text.lower()


@pytest.mark.parametrize("repository", ["not a repo", "owner/_shared", "   ", ""])
def test_a_refused_repository_is_a_422_on_the_form_that_never_runs_gh_and_writes_nothing(client, gh, home, repository):
    response = clone(client, repository)

    assert response.status_code == 422
    assert '<form method="post" action="/ui/repos/new">' in response.text
    assert gh.calls == []
    assert not home.exists()


def test_the_typed_repository_is_shown_again_escaped(client, gh):
    response = clone(client, '"><b>x')

    assert response.status_code == 422
    assert "<b>x" not in response.text
    assert "&lt;b&gt;x" in response.text


@pytest.mark.parametrize("fields", [{}, {"other": "x"}, {"repository": ["a/b", "c/d"]}])
def test_a_missing_or_repeated_field_is_the_rejected_form_page(client, gh, fields):
    response = client.post("/ui/repos/new", data=fields, headers=same_origin_headers())

    assert response.status_code == 422
    assert '<form method="post" action="/ui/repos/new">' not in response.text
    assert gh.calls == []


def test_an_existing_target_is_a_409_with_the_reason_and_leaves_it_alone(client, gh, home):
    (home / "repo" / "repo").mkdir(parents=True)

    response = clone(client)

    assert response.status_code == 409
    assert "already exists" in response.text
    assert gh.calls == []
    assert not (home / "factory.toml").exists()


def test_a_gh_failure_is_a_409_showing_gh_stderr_and_writes_no_config(client, home):
    client.app.state.clone_run = FakeGh(returncode=1, stderr="could not <b>resolve</b>\x1b[31m repo")

    response = clone(client)

    assert response.status_code == 409
    assert "could not &lt;b&gt;resolve&lt;/b&gt;\\x1b[31m repo" in response.text
    assert not (home / "factory.toml").exists()


def test_the_shown_failure_text_is_capped(client):
    client.app.state.clone_run = FakeGh(returncode=1, stderr="x" * 5000)

    response = clone(client)

    assert response.status_code == 409
    assert "x" * 500 in response.text and "x" * 501 not in response.text


@pytest.mark.parametrize(
    ("error", "shown"),
    [(FileNotFoundError("gh"), "gh is not installed"),
     (subprocess.TimeoutExpired("gh", 300), "clone timed out after 300 seconds")],
)
def test_a_missing_gh_or_a_timeout_is_a_409_with_the_reason(client, home, error, shown):
    def fails(argv, **kwargs):
        raise error

    client.app.state.clone_run = fails

    response = clone(client)

    assert response.status_code == 409
    assert shown in response.text
    assert not (home / "factory.toml").exists()


def test_a_malformed_global_config_is_a_409(client, gh, home, monkeypatch):
    def broken():
        raise SettingsError("bad config")

    monkeypatch.setattr("factory.web.routes.harness_home", broken)
    monkeypatch.setattr("factory.clone_repo.harness_home", broken)

    response = clone(client)

    assert response.status_code == 409
    assert "Bad config." in response.text
    assert gh.calls == []


def test_a_clone_already_running_is_a_409_and_does_not_run_gh(client, gh):
    client.app.state.clone_lock.acquire()
    try:
        response = clone(client)
    finally:
        client.app.state.clone_lock.release()

    assert response.status_code == 409
    assert "A clone is already running." in response.text
    assert gh.calls == []


def test_the_lock_is_released_after_a_failure(client, home):
    client.app.state.clone_run = FakeGh(returncode=1)
    clone(client)
    client.app.state.clone_run = FakeGh()

    assert clone(client).status_code == 200


def test_a_config_write_failure_still_reports_the_clone_with_a_warning(client, gh, home, monkeypatch):
    def refuse():
        raise OSError("read-only")

    monkeypatch.setattr("factory.web.routes.ensure_global_config", refuse)

    response = clone(client)

    assert response.status_code == 200
    assert str(home / "repo" / "repo") in response.text
    assert "could not write the global configuration" in response.text.lower()
