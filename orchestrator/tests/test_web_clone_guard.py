import pytest

from webclone import FakeGh
from webhelpers import assert_ui_security_headers
from webposts import same_origin_headers

pytest_plugins = ["webfixtures"]

FORM = {"Content-Type": "application/x-www-form-urlencoded"}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "fh"))
    return tmp_path / "fh"


@pytest.fixture
def gh(client):
    client.app.state.clone_run = FakeGh()
    return client.app.state.clone_run


def _post(client, headers):
    return client.post("/ui/repos/new", content=b"repository=owner%2Frepo", headers={**FORM, **headers})


def test_a_clone_post_without_a_session_is_401_and_clones_nothing(client, gh, home):
    client.cookies.clear()

    response = _post(client, same_origin_headers())

    assert response.status_code == 401
    assert_ui_security_headers(response)
    assert gh.calls == [] and not home.exists()


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},
    {"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"},
    {},
])
def test_a_clone_post_with_a_foreign_or_unvouched_origin_is_403_and_clones_nothing(client, gh, home, headers):
    response = _post(client, headers)

    assert response.status_code == 403
    assert_ui_security_headers(response)
    assert gh.calls == [] and not home.exists()
