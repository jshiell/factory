# Plan 102: approve reports a damaged row as unreadable, not as a changed plan

Todo item (plan 85 accepted risks): "A row turning unreadable between a route's load and `service.approve` gives a 409
with the raw parse text".

## Problem
The approve routes load the task, then `service.approve` loads it again inside `store.update`. If the row cannot be read
on that second load, the store raises `ValueError` (for example a JSON error, or `sqlite_store._task_stored_under`'s id
mismatch), `KeyError` or `TypeError`.

- `service.approve` (`service.py:71-81`) turns every `ValueError` into `PlanChanged(str(error))`. It does this because
  `approve_plan` (`approve_plan.py:55`, `:57`) signals a digest or findings mismatch with a plain `ValueError`.
- The JSON API maps `PlanChanged` to `ApiError(409, "plan changed", str(error))` (`server.py:229`), so the raw parse text
  reaches the client. A `KeyError` or `TypeError` is not caught at all (`server.py:220-231`).
- The web form maps `PlanChanged` to a fixed 409 page (`web/routes.py:485`) and already has `except _UNREADABLE` (500
  page, `routes.py:489`). It never reaches that handler for a `ValueError`, because `service.approve` has already turned
  it into `PlanChanged`.
- Plan 76 D6 chose this on purpose (choice a). `test_web_approve_store_failures.py:41` pins it.
- Every other JSON route answers a damaged row with a fixed 500 `task unreadable` ("task record is unreadable") and logs
  the error once (`load_task`, `server.py:171-177`; `UNREADABLE_BODY` in `test_server_unreadable.py:14`). README:426
  already documents that for "a JSON route that loads a task".
- `service.approve` has two callers: `server.py:226` and `web/routes.py:479`. Nothing else calls `approve_plan` (grep).

## Decisions
1. **Overturn plan 76 D6 a.** A damaged row is reported as unreadable, not as a changed plan. The user asked for this
   item to be planned after being told it reverses D6 a.
2. **`approve_plan` raises `PlanMismatch(ValueError)`**, defined in `approve_plan.py`. `service.approve` catches only
   `PlanMismatch` and turns it into `PlanChanged`. It stays a `ValueError` subclass, so the exception means the same as
   before. `service` imports from `approve_plan`, not the other way round, so `approve_plan.py` is where it can live.
3. **The JSON approve route answers the same fixed 500 as `load_task` and logs the error once.** It catches
   `_UNREADABLE` around `service.approve` and reuses `load_task`'s logging and `ApiError`. This makes the route match
   README:426 and the other JSON routes, so the README needs no change.
4. **The second-load failing store moves to a shared test helper**, `tests/secondload.py`, and both the web and the API
   tests use it. It is not duplicated.
5. **The `PlanChanged` detail text is unchanged** ("plan digest mismatch for <id>" or "review findings mismatch for
   <id>").
6. **The README needs no edit.** Line 48 already says an unreadable id gets the 500 page, and line 426 covers the JSON
   route.
7. **The JSON route catches `_UNREADABLE` around the whole `service.approve` call** (review G1, choice a). This means
   a bug inside `queue`, or a `TypeError` from the write in `SqliteTaskStore.update` (`sqlite_store.py:89-91`), is
   also answered "task unreadable". The web route already behaves this way (`routes.py:489`), and the error is logged.
   Narrowing it to the load alone would need more code for little gain. `load_task`'s docstring (`server.py:172`,
   "only the load is translated") is reworded so the shared helper does not claim otherwise.
   `test_a_failure_after_the_task_loaded_is_not_reported_as_an_unreadable_task` (`test_server_unreadable.py:74`)
   covers other routes and must stay green.
8. **Rejected review finding G4** (tick `docs/todo.md` in cycle 2). `docs/todo.md` is untracked and never committed;
   its item is ticked when the branch merges.
9. **Review finding G5 is out of scope.** The JSON `reject` and `answer` routes have the same second-load hole. It is
   recorded as a new line in `docs/todo.md`.

## Cycles (one commit each, suite green at every commit)
1. **The JSON approve route answers a fixed 500 for a damaged row (red).**
   - Move `_FailsOnSecondLoad` from `tests/test_web_approve_store_failures.py` to `tests/secondload.py` as
     `FailsOnSecondLoad`, and import it in the web test.
   - In `tests/test_server_unreadable.py`, add
     `test_approving_a_task_whose_row_breaks_after_the_load_answers_a_fixed_500_and_logs_the_error`, parametrised over
     `KeyError("broken")` and `TypeError("broken")`. The test does not use the file's `client` fixture:
     - it saves a reviewed task through `ctx.store`;
     - it wraps the store as `wrapped = FailsOnSecondLoad(ctx.store, error)`;
     - it serves `served(replace(ctx, store=wrapped))`;
     - it POSTs `/repos/proj/tasks/<id>/approve` with the plan's digest.

     It checks:
     - the response is 500 with a body equal to `UNREADABLE_BODY`;
     - "broken" is not in the response;
     - exactly one line is logged;
     - `wrapped.loads == 2` and `wrapped.saved == []`.
   - Red today: these errors are not caught, so TestClient re-raises them. That is the red; no 500 assertion is reached.
   - Change: in `server.py`'s `approve`, add `except _UNREADABLE as error:` after the `PlanChanged` clause. Add a
     comment saying it must stay after `InvalidWaiver`, a `ValueError` (as at `routes.py:481`). The clause logs with
     `log_failure("approve task", error)` and raises the same `ApiError(500, "task unreadable", "task record is
     unreadable")`. Pull that `ApiError` and the log call into one small helper, e.g.
     `_unreadable_task(context, error)`, that `load_task` uses too. Reword `load_task`'s "only the load is translated"
     docstring (D7).
   - Files: `server.py`, `tests/secondload.py`, `tests/test_web_approve_store_failures.py`,
     `tests/test_server_unreadable.py`.
2. **Only a real mismatch is a changed plan (red).**
   - In `tests/test_service.py`, add `test_approve_lets_a_row_that_breaks_after_the_load_escape_as_unreadable`:
     - wrap a reviewed task's store as `wrapped = FailsOnSecondLoad(store, ValueError("broken"))`;
     - prime it with one `wrapped.load("a")`, as the routes do, so the load inside `service.approve` is the failing
       second one;
     - `service.approve` raises `pytest.raises(ValueError, match="broken")`, not `PlanChanged`;
     - `wrapped.loads == 2` and `wrapped.saved == []`.
   - Add `ValueError("broken")` to cycle 1's API parametrisation.
   - In `tests/test_web_approve_store_failures.py:41`, change the `ValueError` case from `409, "plan changed"` to
     `500, "is unreadable"`, which is the behaviour change D1 approves. Rename the test to
     `..._gives_the_404_or_unreadable_page_and_saves_nothing`, and drop the D6 a comment.
   - Change: add `class PlanMismatch(ValueError)` to `approve_plan.py`, raise it at `:55` and `:57`, and make
     `service.approve` catch `PlanMismatch` instead of `ValueError`. The `InvalidWaiver` re-raise clause becomes
     unnecessary. Remove it, and remove its now-unused import in `service.py:10` (ruff F401). Nothing else imports
     `service.InvalidWaiver`.
   - Guards that stay green: `test_service.py:98`, `test_server.py:317`, `:328` and `test_web_approve_stale.py:22`.
   - Files: `approve_plan.py`, `service.py`, `tests/test_service.py`, `tests/test_server_unreadable.py`,
     `tests/test_web_approve_store_failures.py`.

## Tests touched by user-visible text
- `tests/test_web_approve_store_failures.py:41`: the expectation changes from "plan changed" (409) to "is unreadable"
  (500). This is intended (D1).
- These stay as they are and must still pass: `tests/test_server.py:317`, `:328` ("plan changed"),
  `tests/test_web_approve_stale.py:22` ("plan changed"), `tests/test_service.py:98` (`PlanChanged`) and
  `tests/test_server_unreadable.py:14` (`UNREADABLE_BODY`, reused).

## Deviations
