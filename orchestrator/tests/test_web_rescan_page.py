import pytest

from factory.server import RescanResult
from webhelpers import assert_ui_security_headers
from webposts import same_origin_headers

pytest_plugins = ["webfixtures"]

FORM = {"Content-Type": "application/x-www-form-urlencoded"}


class FakeRescan:
    """Stands in for the app's rescan: returns `result` (or raises) and counts calls."""

    def __init__(self, result=None, error=None):
        self.result, self.error, self.calls = result or RescanResult(), error, 0

    async def __call__(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def rescan(client):
    client.app.state.rescan = FakeRescan()
    return client.app.state.rescan


def post(client, headers=None, content=b""):
    return client.post("/ui/repos/rescan", content=content, headers={**FORM, **(same_origin_headers() if headers is None else headers)})


def test_the_index_has_a_rescan_button_outside_the_nav_and_the_part_the_stream_replaces(client):
    form = '<form method="post" action="/ui/repos/rescan">'

    page = client.get("/ui/").text

    assert page.count(form) == 1
    assert page.index(form) < page.index('id="repos"')
    assert "Rescan repos</button>" in page[page.index(form):page.index('id="repos"')]
    assert form not in page[page.index("<p>"):page.index("</p>")]


def test_a_rescan_with_new_repos_names_each_and_lists_the_skipped_with_their_reasons(client, rescan):
    rescan.result = RescanResult(started=("new",), skipped={"bad": "settings error: <b>nope</b>"})

    response = post(client)

    assert response.status_code == 200
    assert_ui_security_headers(response)
    assert "Started: new" in response.text
    assert "bad" in response.text and "settings error: &lt;b&gt;nope&lt;/b&gt;" in response.text
    assert "<b>nope</b>" not in response.text
    assert '<a href="/ui/">' in response.text
    assert rescan.calls == 1


def test_a_rescan_that_finds_nothing_says_so(client, rescan):
    response = post(client)

    assert response.status_code == 200
    assert "No new repos." in response.text


def test_a_long_skip_reason_is_capped(client, rescan):
    rescan.result = RescanResult(skipped={"bad": "x" * 100_000})

    assert len(post(client).text) < 20_000


def test_a_skipped_name_with_control_characters_is_shown_escaped(client, rescan):
    rescan.result = RescanResult(skipped={"bad\x1b[31mname": "why"})

    text = post(client).text

    assert "\x1b" not in text


def test_a_rescan_already_running_is_409_and_says_so(client, rescan):
    rescan.result = RescanResult(busy=True)

    response = post(client)

    assert response.status_code == 409
    assert "A rescan is already running." in response.text


def test_a_failed_rescan_says_so_without_the_error_text(client, rescan):
    rescan.result = RescanResult(failed=True)

    response = post(client)

    assert response.status_code == 200
    assert "The rescan failed; see the server log." in response.text


def test_a_malformed_form_is_the_rejected_page_and_does_not_rescan(client, rescan):
    response = client.post("/ui/repos/rescan", content=b"a=1", headers={"Content-Type": "text/plain", **same_origin_headers()})

    assert response.status_code == 422
    assert "could not be accepted" in response.text
    assert rescan.calls == 0


def test_a_rescan_post_without_a_session_is_401_and_does_not_rescan(client, rescan):
    client.cookies.clear()

    response = post(client)

    assert response.status_code == 401
    assert_ui_security_headers(response)
    assert rescan.calls == 0


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},
    {"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "cross-site"},
    {},
])
def test_a_rescan_post_with_a_foreign_or_unvouched_origin_is_403_and_does_not_rescan(client, rescan, headers):
    response = post(client, headers)

    assert response.status_code == 403
    assert_ui_security_headers(response)
    assert rescan.calls == 0


def test_a_rescan_get_is_not_allowed(client, rescan):
    assert client.get("/ui/repos/rescan").status_code in (404, 405)
    assert rescan.calls == 0
