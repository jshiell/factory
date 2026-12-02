import threading
import time

import pytest
from starlette.testclient import TestClient

from factory.repos import RepoRegistry
from factory.server import RescanResult, create_secured_repos_app, load_or_create_token
from factory.task import Task, TaskState
from test_server_repos import make_ctx

TIMEOUT = 10


class Source:
    """A rescan source: returns what it is told, records calls, and can block until released."""

    def __init__(self, started=None, skipped=None):
        self.started, self.skipped = started or {}, skipped or {}
        self.calls = 0
        self.entered, self.release = threading.Event(), threading.Event()
        self.release.set()
        self.error = None

    def __call__(self):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(TIMEOUT)
        if self.error:
            raise self.error
        return dict(self.started), dict(self.skipped)


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def served_with(home, source, skipped=None):
    first = make_ctx(home, "a")
    token = load_or_create_token(first.settings.state_dir)
    app = create_secured_repos_app(RepoRegistry({"a": first}, skipped or {}), token, first.settings.server_allowed_hosts,
                                   first.clock, rescan=source)
    return TestClient(app, base_url="http://127.0.0.1:8765", headers={"Authorization": f"Bearer {token}"})


def rescan(client):
    return client.portal.call(client.app.state.rescan)


def login(client):
    client.get("/ui/login", params={"code": client.app.state.login_codes.issue()})


def test_a_rescanned_repo_is_served_without_a_restart(home):
    source = Source({"new": make_ctx(home, "new")})
    with served_with(home, source) as client:
        login(client)
        assert client.get("/repos/new/tasks").status_code == 404
        assert "new" not in client.get("/repos").json()["repos"]

        result = rescan(client)

        assert result == RescanResult(started=("new",), skipped={})
        assert client.get("/repos").json() == {"repos": ["a", "new"], "skipped": {}}
        assert client.get("/repos/new/tasks").status_code == 200
        for page in ("/ui/", "/ui/costs", "/ui/jobs"):
            assert client.get(page).status_code == 200, page


def test_a_new_repo_serves_its_own_tasks(home):
    source = Source({"new": make_ctx(home, "new")})
    with served_with(home, source) as client:
        rescan(client)

        created = client.post("/repos/new/tasks", json={"goal": "in new"})

        assert created.status_code == 201
        assert client.get("/repos/a/tasks").json()["tasks"] == []


def test_open_index_pages_are_told_about_the_new_repo(home):
    new = make_ctx(home, "new")
    new.store.save(Task(id="in-new", prompt="goal", state=TaskState.QUEUED))
    source = Source({"new": new})
    events: list[str] = []
    first, changed = threading.Event(), threading.Event()
    with served_with(home, source) as client:
        login(client)

        def read():
            block: list[str] = []
            with client.stream("GET", "/ui/events") as response:
                for line in response.iter_lines():
                    if line:
                        block.append(line)
                        continue
                    events.append("\n".join(block))
                    block = []
                    first.set()
                    if "in-new" in events[-1]:
                        changed.set()
                        return

        threading.Thread(target=read, daemon=True).start()
        assert first.wait(TIMEOUT)
        rescan(client)

        assert changed.wait(TIMEOUT), "no event after the rescan"
    assert "in-new" not in events[0]


def test_a_skipped_repo_that_now_starts_leaves_the_skipped_list(home):
    source = Source({"b": make_ctx(home, "b")})
    with served_with(home, source, skipped={"b": "old reason"}) as client:
        assert client.get("/repos").json()["skipped"] == {"b": "old reason"}

        rescan(client)

        assert client.get("/repos").json() == {"repos": ["a", "b"], "skipped": {}}


def test_a_repo_still_refused_stays_skipped_with_the_new_reason(home):
    source = Source(skipped={"b": "still locked"})
    with served_with(home, source, skipped={"b": "old reason"}) as client:
        result = rescan(client)

        assert result == RescanResult(started=(), skipped={"b": "still locked"})
        assert client.get("/repos").json() == {"repos": ["a"], "skipped": {"b": "still locked"}}


def test_a_rescan_with_nothing_new_changes_nothing(home):
    with served_with(home, Source()) as client:
        assert rescan(client) == RescanResult(started=(), skipped={})
        assert client.get("/repos").json() == {"repos": ["a"], "skipped": {}}


def test_a_rescan_while_another_runs_is_busy_and_does_not_call_the_source(home):
    source = Source()
    with served_with(home, source) as client:
        client.app.state.rescan_lock.acquire()

        result = rescan(client)

        assert result == RescanResult(busy=True) and source.calls == 0


def test_a_failing_source_frees_the_lock_and_reports_the_failure(home, capsys):
    source = Source()
    source.error = RuntimeError("secret /private/path")
    with served_with(home, source) as client:
        result = rescan(client)

        assert result == RescanResult(failed=True)
        assert not client.app.state.rescan_lock.locked()
        assert client.get("/repos").json()["repos"] == ["a"]
    assert "secret /private/path" in capsys.readouterr().err


def test_a_cancelled_request_does_not_free_the_lock_while_the_source_runs_and_the_repo_is_still_wired(home):
    source = Source({"new": make_ctx(home, "new")})
    source.release.clear()
    with served_with(home, source) as client:
        state = client.app.state
        future = client.portal.start_task_soon(state.rescan)
        assert source.entered.wait(TIMEOUT)

        future.cancel()
        time.sleep(0.2)
        assert state.rescan_lock.locked()

        source.release.set()
        deadline = time.monotonic() + TIMEOUT
        while ("new" not in state.registry.started_names or state.rescan_lock.locked()) and time.monotonic() < deadline:
            time.sleep(0.02)

        assert state.registry.started_names == ("a", "new") and not state.rescan_lock.locked()
        assert client.get("/repos/new/tasks").status_code == 200


def test_an_app_built_without_a_source_has_a_rescan_that_starts_nothing(home):
    first = make_ctx(home, "a")
    token = load_or_create_token(first.settings.state_dir)
    app = create_secured_repos_app(RepoRegistry({"a": first}, {}), token, first.settings.server_allowed_hosts)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.portal.call(app.state.rescan) == RescanResult(started=(), skipped={})
