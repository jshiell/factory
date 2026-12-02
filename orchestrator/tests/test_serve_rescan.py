import asyncio
import io

import pytest
from starlette.testclient import TestClient

from factory.cli import IO, main
from factory.lock import AlreadyRunning, state_lock
from factory.process_registry import ReapResult
from factory.server import RescanResult
from servecli import make_server


def serve_with_rescans(ctx, rescans=1):
    """Run `serve`; the listening fake rescans `rescans` times, keeping each result, and checks what a rescan holds."""
    results, held = [], []

    def listen(app, host, port):
        for _ in range(rescans):
            results.append(asyncio.run(app.state.rescan()))
        for name, context in getattr(ctx, "late", {}).items():
            try:
                with state_lock(context.settings.state_dir):
                    held.append((name, False))
            except AlreadyRunning:
                held.append((name, True))
        ctx.served.append((app, host, port))

    ctx.serve = listen
    out, err = io.StringIO(), io.StringIO()
    code = main(["serve"], IO(io.StringIO(), out, err), ctx)
    return code, out.getvalue(), err.getvalue(), results, held


def test_a_rescan_during_serve_starts_the_repo_and_keeps_its_state_dir_claimed(tmp_path):
    ctx = make_server(tmp_path, ("a",), later=("late",))

    code, _, _, results, held = serve_with_rescans(ctx)

    assert code == 0
    assert results == [RescanResult(started=("late",))]
    assert held == [("late", True)]
    assert ctx.rescan_calls == [frozenset({"a"})]
    assert len(ctx.late["late"].reaped) == 1


def test_the_state_dir_a_rescan_claimed_is_released_when_serve_returns(tmp_path):
    ctx = make_server(tmp_path, ("a",), later=("late",))

    serve_with_rescans(ctx)

    with state_lock(ctx.late["late"].settings.state_dir):
        pass


def test_a_second_rescan_leaves_out_what_the_first_started(tmp_path):
    ctx = make_server(tmp_path, ("a",), later=("late",))

    _, _, _, results, _ = serve_with_rescans(ctx, rescans=2)

    assert results == [RescanResult(started=("late",)), RescanResult()]
    assert ctx.rescan_calls == [frozenset({"a"}), frozenset({"a", "late"})]


def test_a_rescan_reports_what_it_reaped_and_what_it_skipped_as_startup_does(tmp_path):
    ctx = make_server(tmp_path, ("a",), later=("late",))
    ctx.rescan_skipped = {"bad": "settings error: nope"}
    ctx.late["late"].reap = lambda records: ReapResult([type("Rec", (), {"task_id": "t", "stage": "plan", "pid": 7})()], [])

    _, out, err, results, _ = serve_with_rescans(ctx)

    assert "late: killed orphan of t (plan), pid 7" in out
    assert "skipped repo bad: settings error: nope" in err
    assert results[0].skipped == {"bad": "settings error: nope"}


def test_a_repo_found_by_the_rescan_is_served(tmp_path):
    ctx = make_server(tmp_path, ("a",), later=("late",))
    serve_with_rescans(ctx)

    (app, _, _), = ctx.served
    token = (ctx.settings.home / "_server" / "token").read_text().strip()
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        listed = client.get("/repos", headers={"Authorization": f"Bearer {token}"}).json()
    assert listed["repos"] == ["a", "late"]


def test_without_a_rescan_source_a_rescan_starts_nothing(tmp_path):
    ctx = make_server(tmp_path, ("a",))

    _, _, _, results, _ = serve_with_rescans(ctx)

    assert results == [RescanResult()]


@pytest.mark.parametrize("rescans", [1, 3])
def test_the_serve_lock_is_free_after_rescans(tmp_path, rescans):
    ctx = make_server(tmp_path, ("a",), later=("late",))

    serve_with_rescans(ctx, rescans)

    with state_lock(ctx.settings.home / "_server"):
        pass
