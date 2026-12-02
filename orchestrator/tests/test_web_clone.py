import pytest

from factory.init_config import TEMPLATE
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


def test_a_config_write_failure_still_reports_the_clone_with_a_warning(client, gh, home, monkeypatch):
    def refuse():
        raise OSError("read-only")

    monkeypatch.setattr("factory.web.routes.ensure_global_config", refuse)

    response = clone(client)

    assert response.status_code == 200
    assert str(home / "repo" / "repo") in response.text
    assert "could not write the global configuration" in response.text.lower()
