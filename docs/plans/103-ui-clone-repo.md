# Plan 103: clone a repo from the web UI

Todo item: "add UI task to clone repo and generate default config" (`docs/todo.md:4`).

## Problem
Cloning a repo is CLI-only (`factory clone`, `cli/admin.py:77`, `clone_repo.py:53 clone_repository`). README:26 says the
browser is the only task interface, yet a user must leave it to add a repo. The request: a web UI feature that clones a
repo and adds a default configuration if none exists.

What grounding found:
- `clone_repository(spec, io, run)` (`clone_repo.py:53`) validates the spec, refuses an existing target, runs
  `gh repo clone`, cleans up on failure and prints through `io`. It has no timeout, does not report `gh`'s own error
  text (the CLI shows it because `gh` inherits stderr), and catches only `FileNotFoundError`. Its second call, `git
  remote get-url`, already passes `capture_output=True, text=True` (`clone_repo.py:70-71`).
- The "default configuration" already exists as `init_config.TEMPLATE`, written to `<home>/factory.toml` by
  `init_global_config` (`init_config.py:43`), which refuses to overwrite and also creates `<home>/_shared/plugins`. A
  repo's own `.factory/factory.toml` is optional (README:63).
- The multi-repo app mounts the repos found at startup and no more (`server.py:492-507`, `RepoRegistry` built once).
  A repo cloned while the server runs is not served until restart; the CLI already says so (`clone_repo.py:74`).
- The job store is per repo (`JobStore(ctx.settings.db_path)`, `server.py:499`); a clone has no repo yet, so it cannot
  be a job.
- `/ui` writes are POST forms: `_read_form`, `_single`, `_bad_form_page` (`web/routes.py:341-374`; a bad form is a
  **422**, README:47) and the guard (`server.py:617-652`; origin check `:559-590`) already cover a new route.
- `guarded.state = app.state` (`server.py:659`), so `client.app.state.<x> = fake` reaches what routes read through
  `request.app.state`.
- `harness_home()` and `global_config_path()` resolve the home at call time (`settings.py:355-377`) and can raise
  `SettingsError` (malformed global config, relative `FACTORY_HOME`). Neither test `ctx` fixture sets `FACTORY_HOME`
  (`webfixtures.py`, `test_web_sentence_case.py`), so a test that reaches the clone must set it.
- `kill_tree(pid)` (`process.py:39`) kills every descendant, then the process group.

## Decisions
1. **Default configuration = the global template only** (user choice). After a successful clone, if
   `<home>/factory.toml` does not exist, write `TEMPLATE` and create `<home>/_shared/plugins`, exactly what
   `factory init` does. The checkout is not touched. The write happens only after a successful clone. If the write
   fails with `OSError`, the page still reports the clone as done and adds a warning line (review 9).
2. **Restart to activate** (user choice). The success page says to restart the server (`factory serve`). A new todo
   line asks for a rescan without restart (cycle 8; `docs/todo.md` is untracked).
3. **Synchronous clone with a timeout** (user choice). The POST handler runs `clone_repository` in a worker thread
   (`asyncio.to_thread`) so the event loop keeps serving.
4. **Form on a new page `/ui/repos/new`**, linked from the index beside "New task" (outside the SSE-swapped `#repos`).
   One text field `repository`; label "Repository"; hint `For example <code>owner/repo</code> or a GitHub URL.`
   (capitalised, so the sentence-case guard passes, review 6); button "Clone repo".
5. **The production runner is a real, tested function** `run_with_timeout(argv, timeout=CLONE_TIMEOUT_SECONDS, **kwargs)`
   in `clone_repo.py` (review 1, 2, 11). It uses `Popen(start_new_session=True)` (no controlling terminal), sets
   `GIT_TERMINAL_PROMPT=0` and `GH_PROMPT_DISABLED=1` in the child's environment, applies `text=True, errors="replace"`
   and `capture_output` with `kwargs.setdefault` (so a caller that passes them, as `clone_repository` does, does not
   clash), and on timeout calls `kill_tree(pid)`, reaps the child, closes its pipes, and re-raises
   `subprocess.TimeoutExpired`. `CLONE_TIMEOUT_SECONDS = 300`. Its tests run real short subprocesses.
6. **`clone_repository` gets two CLI-compatible changes** (review 11): a `TimeoutExpired` branch that removes the
   partial destination (it did not exist before the call) and the directories the call created, prints "clone timed
   out after N seconds" and returns 1; and printing `getattr(completed, "stderr", None)` to `io.stderr` on a failed
   `gh` call. The CLI's runner does not capture, so its output is unchanged. `FakeGh` has no `stderr`, hence `getattr`.
7. **Status codes.** A bad form (missing, repeated or oversized field, wrong content type) is the existing
   `form_rejected` page, **422** (review 4). A `RepositoryError` and a blank field are also 422, on the clone form with
   a message; tests tell the two apart by body. Every other failure (target exists, `gh` missing or failing, timeout,
   `SettingsError`, a clone already running) is **409** on the clone form (user choice; consistent with the other
   refusal pages). Success is a 200 page, not a redirect, because there is no repo page until restart.
8. **Shown text is data.** It passes through `escape_control`, is capped at `_ERROR_LIMIT` (500) characters, and sits
   in a `<pre>` (autoescaped). That includes `RepositoryError` text, which embeds the raw spec (review 12). A blank
   field gets its own message, "The repository cannot be blank." The typed value is refilled after a 422 or 409.
9. **One clone at a time** (review 7). `app.state.clone_lock = threading.Lock()`; the route does a non-blocking
   `acquire`, and a second request gets 409 "A clone is already running." The lock is released in `finally`.
10. **Test seams on `app.state`:** `clone_run` (default `run_with_timeout`) and `clone_lock`. Web tests replace
    `clone_run` with a `FakeGh`-style runner so the real `clone_repository` logic runs with no `gh` or network, and an
    autouse fixture in each new test module sets `FACTORY_HOME=<tmp_path>/fh` (review 3). The sentence-case entries
    use custom fetches that do the same inside `pytest.MonkeyPatch.context()` and assert the real home is untouched.
11. **The route passes `SimpleNamespace(stdout=StringIO(), stderr=StringIO())` as the IO**, not `factory.cli.IO`
    (`clone_repository` uses only those two attributes; avoids importing the CLI into the web layer, review 13).
12. **CLI `factory clone` keeps its behaviour** and does not write the global template; README says so.
13. **Shutdown during a clone is accepted** (user choice, review 8): a Ctrl-C while a clone runs may wait for the
    worker thread, up to the 300 s timeout (unverified for this server's `ctx.serve`); the README notes it.
14. **README states the trust model** (review 15): anyone holding a UI session, including a host listed in
    `server_allowed_hosts`, can now put any GitHub repo on the host, and it is served after the next restart. That is
    the same trust as creating tasks.
15. **Unverified:** that a stray `git` cannot outlive `kill_tree` (the group and descendants are killed; the partial
    directory is removed regardless).

## Cycles (one commit each, suite green at every commit)
1. **Write the global template only when missing (red).**
   - Tests in `test_init_config.py`: `ensure_global_config()` returns the path and writes `TEMPLATE` plus
     `_shared/plugins` when absent; returns `None` and leaves an existing file untouched.
   - Change: extract `ensure_global_config() -> Path | None` in `init_config.py`; `init_global_config` calls it and
     keeps its messages. Existing tests stay green.
2. **The timeout runner (red).**
   - Tests in `test_clone_repo.py`, real subprocesses (close pipes; the leak guard fails a test that leaks): a caller
     passing `capture_output=True, text=True` works and returns `str` output; a child that spawns a sleeping
     grandchild and outlives the timeout raises `TimeoutExpired`, and both processes are gone; the child's environment
     has `GIT_TERMINAL_PROMPT=0` and `GH_PROMPT_DISABLED=1`.
   - Change: `run_with_timeout` and `CLONE_TIMEOUT_SECONDS` in `clone_repo.py`.
3. **`clone_repository` handles a timeout and reports `gh`'s stderr (red).**
   - Tests in `test_clone_repo.py`: a runner raising `TimeoutExpired` makes it return 1, print "clone timed out", and
     remove the partial destination and the created ancestors; a failing runner whose result has `stderr="boom"` prints
     "boom" to `io.stderr`; existing `FakeGh` tests pass unchanged.
   - Change: `clone_repo.py` only.
4. **The clone form page and its link (red).**
   - Tests (new `test_web_clone_page.py`): `GET /ui/repos/new` is 200 with security headers and has
     `<form method="post" action="/ui/repos/new">` and `<input type="text" name="repository"`; the index has
     `<a href="/ui/repos/new">Clone repo</a>` once, before `id="repos"`; no session gives 401. Add
     `"clone page": (get_page("/ui/repos/new"), ())` to `PAGES` in `test_web_sentence_case.py`.
   - Change: `web/routes.py` (`_clone_page`, route), `templates/repos_new.html`, `templates/repos_page.html`.
5. **POST clones, writes the template and reports success (red).**
   - Tests (new `test_web_clone.py`, autouse `FACTORY_HOME` and fake `clone_run`): posting `repository=owner/repo`
     returns 200, runs `gh repo clone ... <home>/repo/repo --no-upstream` (assert argv), writes `<home>/factory.toml`;
     the page names the destination, says the global config was written, and says to restart the server. A
     pre-existing `factory.toml` is not overwritten and the page does not claim it was. An `OSError` from the config
     write still gives the success page with a warning. The success page is added to `PAGES` through a custom fetch
     that sets `FACTORY_HOME` and a fake runner, and asserts the real home is untouched.
   - Change: `server.py` sets `app.state.clone_run = run_with_timeout` and `app.state.clone_lock`; `routes.py` gets
     `_clone` (form, lock, `clone_repository` via `to_thread`, `ensure_global_config`); `templates/repo_cloned.html`.
6. **Refusals and failures keep the form and write nothing (red, parametrised).**
   - 422 on the clone form (distinguished from `form_rejected` by body): not GitHub, reserved name (`owner/_shared`),
     blank; no runner call; the typed value refilled, escaped.
   - 409 with the text shown: target exists, `gh` failure with stderr, missing `gh`, `TimeoutExpired`, `SettingsError`
     (a malformed global config), and a clone already running (lock held; the runner is not called). Text escaped
     (`<b>` shown as `&lt;b&gt;`, control characters escaped) and capped at 500. No `factory.toml` written.
   - 422 `form_rejected`: a repeated or missing `repository` field.
   - Add the 422 and 409 pages to `PAGES` through custom fetches.
   - Change: `routes.py` and `repos_new.html` (message block).
7. **Guard (parametrised, a guard, not red).** `POST /ui/repos/new` without a session is 401, and with a foreign or
   unvouched `Origin` is 403 (the cases of `test_web_new_task_guard.py`); the runner is never called.
8. **Docs and todo.**
   - README: "Cloning a repo" gets a "From the browser" bullet (form at `/ui/repos/new`, writes the global template if
     missing, 300 s timeout, one clone at a time, restart needed, shutdown note, trust model); update the Quick start
     (line 19), line 26, line 34 (`gh` is also needed by the browser clone), line 38 (what the web UI can do), and the
     `clone` table row. Grep the tests for any README string they pin first.
   - `docs/todo.md` (untracked): tick item 4 as `(plan 103)`; add "Rescan repos without restarting the server (plan 103)".

## Tests touched by user-visible text
- `test_web_new_task_link.py` (index link order; counts only the New task link, stays green).
- `test_web_sentence_case.py` (`PAGES` gains the clone page, the success page, and the 422 and 409 pages).
- `test_ui_repos.py`, `test_web_ui_guard.py`, `test_web_new_task_page.py` (index, guard and page behaviour; unchanged,
  re-run; their existence and use of `app.state` were not read by the reviewer).
- `test_clone_repo.py` and `test_init_config.py` (messages kept; new cases added).

## Deviations

- Cycle 2 (36f66ad): the runner tests are in `tests/test_clone_runner.py`, not `test_clone_repo.py`, and the shared `FakeGh` lives in `tests/webclone.py` (added in a11a504, cycle 5). README Quick start (line 19) is unchanged; line 24 now mentions the browser clone, and line 26 is about tasks and stays accurate.
