# Plan 104: rescan repos without restarting the server

Todo item: "Rescan repos without restarting the server (plan 103)" (`docs/todo.md:5`).

## Problem
The server serves the repos found at startup and no more. A repo cloned from the browser (plan 103) or put under the
home by hand is not live until `factory serve` restarts, and the clone success page says so
(`web/templates/repo_cloned.html:6`). The request: rescan the available repos after a clone, and on demand.

What grounding found:
- Repos are discovered once: `_serve` calls `ctx.load_repos()` (`cli/admin.py:55`), `claim_server` claims each repo's
  state dir on an `ExitStack` that stays open for the whole serve (`server.py:690-711`; `claim_state_dir`: state lock,
  one reap, interrupt unfinished jobs) and yields a `RepoRegistry` built once (`repos.py:20-37`).
- `_build_repos_app` wires each started repo once, in a loop: `JobStore`, `api_routes`, a `Mount(f"/repos/{name}")`,
  and an entry in `app.state.repos` (`server.py:494-516`). The catch-alls `/repos/{repo}` and `/repos/{repo}/{rest}`
  come after the mounts and answer 404 for an unknown or skipped repo (`server.py:489-492, 508`). Starlette copies the
  routes list (`Router.__init__`), so an insert must target `app.router.routes`, not the local `mounts`.
- Pages read `state.registry.started_names` and index `state.repos[name]` or `registry.get(name)` in the same tick:
  the index and its SSE stream (`web/routes.py:857-876`), costs and jobs (`:169, :233`), the task form
  (`:748-841`). A name in the registry without its wiring is a `KeyError`.
- `ServerContext.load_repos` builds a context for every directory, including started ones (`cli/__init__.py:273-285`,
  `cli/base.py:92-101`); rebuilding a started repo's context re-prints its settings warnings, makes another client
  and subscribes the store again (stores open a connection per transaction, `sqlite_store.py:30`, so not a second
  database handle).
- A skipped repo is invisible in the UI: `_repos_context` lists started repos only (`web/routes.py:862`).
- The index SSE stream re-renders only when `changes.version` moves (`routes.py:874-876, 933-945`); nothing moves it
  when a repo is added.
- Spike (run): inserting a `Mount` into `app.router.routes` of a running `Starlette` app, before a catch-all
  `Route`, makes the new path answer on the next request (404 before, 200 after). Verified by source (review):
  `Router.app` iterates `self.routes` with no `await` between matches (`starlette/routing.py:697-733`), and every UI
  handler is `async def`, so an insert and publish with no `await` between them on the loop cannot interleave with
  route matching or a page render.
- The job worker is one thread for every repo and takes its `JobStore` per submission (`job_runner.py:13-53`,
  `server.py:452-459`), so a repo added later needs no worker change.
- `state_lock` is an `flock` on a fresh fd (`lock.py:16-19`): a claimed repo that is never released blocks a
  re-claim in the same process with `AlreadyRunning`.

## Decisions
1. **Scope: start new, retry skipped.** A rescan starts repos that appeared since startup and retries skipped ones.
   Started repos are never touched (no settings reload, no restart of their state). A repo that fails again stays
   skipped with its reason, and a name that has vanished leaves the skipped list. (User choice.)
2. **Triggers: automatic after a clone, plus a UI button.** `POST /ui/repos/rescan` from a "Rescan repos" button on the
   index; a successful clone rescans before its success page. UI only: no JSON endpoint and no CLI command. (User
   choice.)
3. **The clone page** (user choice for the cases below): the new repo started: a link to it; skipped: a 200 that shows
   the reason and says to fix it and press Rescan; neither started nor skipped (the rescan found nothing, or the
   no-op rescan every existing clone test hits): "The repo is not live yet. Use Rescan repos on the index."; the
   rescan busy or raised: a warning. All are 200 and name the destination. The restart sentence goes.
4. **The on-demand rescan shows a result page** listing newly started repos and every skipped repo with its reason, with
   a link back to the index. 200 always, except 409 "A rescan is already running." A rescan that raises is a 200 with
   the generic sentence "The rescan failed; see the server log." (user choice); the exception is logged, never shown
   (it can hold paths).
5. **Publish order: wire, then publish, with no `await` between.** The app builds the repo's `JobStore`, routes and
   `state.repos` entry, inserts the `Mount` before the catch-all route object (found by reference with
   `routes.index`), and only then adds the name to the registry, then calls `changes.notify()` so open index pages
   re-render. Reason: the `KeyError` above, the SSE finding, and the verified no-interleave property.
6. **The registry is changed in place, never replaced.** `RepoRegistry.add(started, skipped)` merges `started` into the
   started set, replaces `skipped`, and drops any skipped name that is started; it never removes a started name
   (Decision 1). `app.state.registry` stays the same object, because the SSE closure holds it. Every reader and the
   add run on the loop, so no swap is needed.
7. **Claims stay on the serve's `ExitStack` and cannot be stranded.** `Claimed.claim_more(contexts, skipped)` enters new
   `claim_state_dir`s on the same stack and returns `(started, skipped, reaped)`, where `started` holds every repo
   that is claimed but not yet wired (so a rescan that failed after claiming is finished by the next one rather than
   re-claiming, which `flock` would refuse). A name already wired is ignored. `StartRefused` gives its reason; any
   other `Exception` gives a generic reason and a `log_failure` (no paths shown) and the other repos carry on. After
   the serve's stack closes (a flag set in `claim_server`'s `finally`) it refuses, so a late call cannot leak a lock.
   The reap results are added to `claimed.reaped` and printed like startup's.
8. **Do not rebuild started repos.** `ServerContext` gets `rescan_repos: Callable[[frozenset[str]], tuple[dict, dict]] |
   None` (default `None`); `_load_repos(home, skip=frozenset())` leaves out the names in `skip` before
   `build_context`. `load_repos` is unchanged. `_serve` builds the source at call time:
   `lambda: claimed.claim_more(*ctx.rescan_repos(frozenset(claimed.registry.started_names)))`, so a second rescan
   never rebuilds what the first started. When `rescan_repos` is `None` (every existing `make_server` fake) it is the
   no-op of Decision 10.
9. **Blocking work runs off the event loop, in one shielded task.** `app.state.rescan()` is async: non-blocking acquire
   of `app.state.rescan_lock` (else the busy result), then one task, shielded with `asyncio.shield`, that runs the source
   in `asyncio.to_thread`, then wires, adds and notifies with no `await`, and releases the lock in its own `finally`
   (not the handler's), so a cancelled request cannot free the lock while the claim thread still runs. The clone
   takes the rescan lock only around its rescan call (by calling `rescan()`), not for the whole `gh` clone, so
   the button is not 409 for up to 300 s.
10. **An app built without a rescan source** (every existing test, `create_secured_repos_app` called directly) gets a
    no-op rescan that starts nothing and reports no skips, so the index button and page need no conditional.
11. **The CLI `factory clone` is unchanged**, including its "restart the server" line (`clone_repo.py:104`; pinned by
    `test_clone_repo.py:139`): the CLI has no server in hand. The leftover-records refusal text `...and start again`
    (`server.py:679`; pinned by `test_server_startup.py:124`) becomes `...and rescan or start again`, in cycle 2.
12. **Shown text** (skip reasons, repo names) goes through `_safe` and `_truncated` to `_ERROR_LIMIT` as in plan 103.
13. **The button is a POST form**, not a link: `<form method="post" action="/ui/repos/rescan"><button>Rescan repos`
    on its own line under the nav `<p>` (a `<form>` cannot sit inside a `<p>`). The route reads the form as the other
    bodyless POSTs do (`_action_post`: `await _read_form(request)`, a bad form is the 422 `form_rejected` page).
14. **Not verified:** that uvicorn's `asyncio_run` is `asyncio.run` on 3.14 (so the default executor is joined before the
    stack closes), and that `TaskChanges.notify` is safe on the loop thread (stores call it from worker threads);
    cycle 5 tests the notify, and the closed-stack flag covers the first.

## Cycles (one commit each, suite green at every commit)
1. **Registry add.** Tests (`test_repo_registry.py`): `add(started, skipped)` makes a new context available to `get` and
   `started_names`; replaces `skipped` (a re-skipped reason is raised by `get`); a name passed as skipped that is
   started stays started and leaves `skipped`; an existing started repo survives an `add` that omits it; a caller
   holding the old `started_names` tuple is unaffected. Change: `RepoRegistry.add`. Files: `repos.py`,
   `tests/test_repo_registry.py`.
2. **Claim more.** Tests (`test_claim_server.py`): inside `claim_server`, `claimed.claim_more({"b": ctx_b}, {"x": "why"})`
   returns `({"b": ctx_b}, {"x": "why"}, reaped)` with `b` reaped once, its lock held until the server exits and
   released after; a name already wired is not claimed again, and one claimed but not yet wired is returned again
   without a second claim; a context whose state lock is held elsewhere is skipped with the `StartRefused` text and
   does not stop the others; a context whose reap raises `OSError` is skipped with a generic reason (no exception text)
   and the others carry on; after `claim_server` exits it raises. The leftover-records message gains "rescan or" (the
   `test_server_startup.py:124` pin changes in this commit). Change: `Claimed` gains the stack, a claimed dict and a
   closed flag, and `claim_more`, over the loop body of `claim_server`. Files: `server.py`,
   `tests/test_claim_server.py`, `tests/test_server_startup.py`.
3. **Load without the started repos.** Test (new `tests/test_load_repos.py`, real temp home, real settings loading as
   `_load_repos` does): `_load_repos(home, skip={"a"})` returns contexts only for the other repos (and builds none for
   `a`) and still reports discovery problems; empty `skip` equals today's result (guard for
   `test_cli_serve_repos.py`). Change: `skip` parameter, `ServerContext.rescan_repos`, `_server_context` sets it.
   Files: `cli/__init__.py`, `cli/base.py`.
4. **Refactor: one function wires a repo.** No new test (`test_server_repos.py`, `test_ui_repos.py` and the web suite are
   the guard): extract the loop body of `_build_repos_app` into `start_repo(name, ctx) -> Mount` (JobStore,
   `api_routes`, `repos[name]`); the loop appends the Mounts. A reference to the first catch-all is kept. File:
   `server.py`.
5. **Rescan in the app.** Tests (`test_server_rescan.py`, `serving.py`-style helpers, a fake source returning a second
   repo): before `await app.state.rescan()`, `GET /repos/new/tasks` is 404 "unknown repo" and `GET /repos` omits
   `new`; after, `/repos` lists it, `/repos/new/tasks` is 200, the index page, `/ui/costs` and `/ui/jobs` render it
   without error, and `GET /repos` never lists a repo in both `repos` and `skipped`; the SSE index stream sends an
   event naming the new repo (finding on open tabs); a previously skipped repo that now starts leaves `skipped`; a
   repo still refused stays skipped with its reason; a rescan with nothing new changes nothing; the lock held gives
   the busy result without calling the source; a source that raises releases the lock and reports the failure; a
   caller cancelled while the source is blocked on an event does not release the lock early, and the repo is still
   wired when the source returns. Change: `create_secured_repos_app(..., rescan=None)`; `_build_repos_app` builds
   `app.state.rescan` and `rescan_lock`, inserts the `Mount` before the catch-all route in `app.router.routes`,
   adds to the registry, then `changes.notify()`, and returns `RescanResult(started, skipped, failed)`; the default is
   the no-op of Decision 10. Files: `server.py`, `tests/test_server_rescan.py`.
6. **Serve wires it.** Tests (`test_cli_serve_repos.py`, `servecli.make_server` gains a `rescan_repos` fake): the rescan runs
   inside the `serve` fake via `asyncio.run(app.state.rescan())` (the stack is closed once `serve` returns): the
   fake source is called with the names started at startup, a repo it returns is live, its state dir is claimed and
   `_print_reaped` and skip lines are printed as at startup; a second rescan calls `rescan_repos` with the first's
   repo in `skip`; the lock is released after `_serve` returns (taking `state_lock` again succeeds); with
   `rescan_repos` unset the rescan is the no-op. Change: `_serve` builds the source of Decision 8 and passes it. Files:
   `cli/admin.py`, `tests/servecli.py`.
7. **Rescan page and button.** Tests: `GET /ui/` has a POST form button "Rescan repos" (`<form method="post"
   action="/ui/repos/rescan">`) outside the nav `<p>` (new `test_web_rescan_page.py`, same shape as
   `test_web_clone_page.py`); `POST /ui/repos/rescan` gives (a) 200 listing the newly started repo with a link, (b) 200
   listing a skipped repo with its escaped, capped reason, (c) 200 "No new repos." and no skipped list, (d) 409 "A
   rescan is already running." with the lock held, (e) 200 "The rescan failed; see the server log." when the rescan
   raises, with no exception text, (f) the 422 `form_rejected` page for a bad form, (g) the guard cases parametrised like
   `test_web_clone_guard.py` (401 without a session, 403 for a foreign or missing Origin) with the rescan never
   called. Pages added to `PAGES` in `test_web_sentence_case.py`. Change: routes, `repos_rescanned.html`, the form in
   `repos_page.html`. Files: `web/routes.py`, templates, tests.
8. **Clone rescans.** Tests (`test_web_clone.py`; the `client` fixture's no-op rescan covers "neither"): after a
   successful clone `app.state.rescan` is called once, after the template write and not while the clone lock blocks the
   rescan lock; started: the page links to the new repo; skipped: a 200 with the escaped reason and "Rescan";
   neither: "The repo is not live yet. Use Rescan repos on the index."; rescan busy or raising: a 200 with a warning
   and the destination; no "restart the server" on the page. The line-35 assertion changes and
   `test_a_clone_runs_gh_into_the_home_and_names_the_destination_and_the_restart` is renamed in this commit. Change:
   `_clone_locked` calls `app.state.rescan()`, `repo_cloned.html`. Files: `web/routes.py`, `repo_cloned.html`,
   `tests/test_web_clone.py`, `tests/test_web_sentence_case.py` (the success page entry).
9. **Docs and todo.** README: the "From the browser" bullet loses its restart sentence and keeps the shutdown note; a
   "Rescanning repos" bullet (the index button, the automatic rescan after a clone, retried skips, started repos
   untouched, a CLI clone is picked up by the button); Quick start and Web UI text if they mention restarting. Grep the
   tests for README strings first. `docs/todo.md` (untracked): tick the item `(plan 104)`.

## Tests touched by user-visible text
- `test_web_clone.py:35` pins "restart the server" on the clone page, and `:29` names it (changed in cycle 8).
- `test_clone_repo.py:139` pins the CLI's restart line (unchanged; Decision 11).
- `test_server_startup.py:124` pins "and start again" (changed in cycle 2).
- `test_web_new_task_link.py`, `test_web_clone_page.py` (index nav links; re-run, they count their own link only; not
  yet read for the nav restructure of cycle 7).
- `test_web_sentence_case.py` (`PAGES` gains the rescan result pages and the changed clone page).
- `test_ui_repos.py`, `test_server_repos.py`, `test_repo_registry.py`, `test_claim_server.py`, `test_cli_serve_repos.py`
  (index, wiring, registry and serve behaviour; extended or re-run).

## Deviations
- 13e64ad: `tests/test_server_startup.py` regex updated for the new refusal text ("rescan or start again"), as the plan said.
- 851ef31, a66a5c1: the plan named `test_cli_serve_repos.py`, which does not exist. The tests are in `tests/test_serve_rescan.py` (new), `tests/test_server_rescan.py` (new) and `tests/servecli.py` (`make_server` gained a `later=` option).
- 851ef31: `RescanResult` also has `busy` (a rescan refused because another runs), beside `started`, `skipped` and `failed`.
- a66a5c1: the rescan source returns `(started, skipped)`; the reaped-orphan and skipped lines are printed by `_serve`'s wrapper (`_rescan_source`), not by the source's caller.
- 3bd34cd: the result page names the started repos instead of linking them, because the UI has no per-repo page; the index already shows them.
- d34950e: `repos_new.html` now says "It is served once the server rescans for repos." in place of "after the next restart".
- The `docs/todo.md` item named plan 103; it is ticked as plan 104 (file not committed).
- d34950e: the clone result page says "The repo is now served." without a link, for the same reason as 3bd34cd (no per-repo page).
