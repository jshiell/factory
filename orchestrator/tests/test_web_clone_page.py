from webhelpers import assert_ui_security_headers

pytest_plugins = ["webfixtures"]


def test_the_clone_form_has_a_repository_text_field_posting_to_itself(client):
    response = client.get("/ui/repos/new")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert_ui_security_headers(response)
    assert '<form method="post" action="/ui/repos/new">' in response.text
    assert '<input type="text" name="repository"' in response.text
    assert "Clone repo</button>" in response.text


def test_the_index_links_to_the_clone_form_outside_the_part_the_stream_replaces(client):
    link = '<a href="/ui/repos/new">Clone repo</a>'

    page = client.get("/ui/").text

    assert page.count(link) == 1
    assert page.index(link) < page.index('id="repos"')


def test_the_clone_form_without_a_session_is_401(client):
    client.cookies.clear()

    assert client.get("/ui/repos/new").status_code == 401
