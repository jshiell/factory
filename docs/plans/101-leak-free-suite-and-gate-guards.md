# Plan 101: leak-free suite and gate guards

## Problem
A flaky-test hunt (22 full-suite runs, 2026-11-29) found no failures in normal runs: 8 serial runs in random order
(pytest-randomly via `uv run --with`; seeds include 703440549, 104993964, 477944132, 728298188 and 269509410), 4 plain
xdist runs and 7 xdist runs in random order. Every `-W error` run failed (5 of 5; seeds 1061496744, 287559521, 838846252,
357323116, 802065710): the same 15 tests each time, plus a rotating set of one-off tests. All of them are leaked
resources surfacing as unraisable `ResourceWarning`s. None is a race. The diagnosis was confirmed with tracemalloc.

| Failing test(s) | Leak | Site | Kind |
|---|---|---|---|
| `test_process::test_a_record_that_cannot_be_written_kills_the_launched_command_and_raises` | The killed child is never reaped (zombie; `Popen.__del__` warns) | `process.py:66` → `Tracker.launched` (`process_registry.py:198-202`) kills and re-raises from `__enter__`, so the `with` body's `wait` never runs | **src** |
| `test_runner::test_guard_an_agent_whose_record_cannot_be_written_is_killed_and_the_run_raises` | Same | `runner.py:81` | **src** |
| `test_lock`: three holder tests | Holder's stdin/stdout pipes | `tests/test_lock.py:18-30` (`release` never closes them) | test |
| `test_server_startup::test_claiming_kills_a_live_orphan…` | Leader's stdout pipe | `tests/test_server_startup.py:100` | test |
| `test_cli_wiring`: 9 teardown errors | Server stdout/stderr pipes | `project` fixture teardown, `tests/test_cli_wiring.py:80-82` | test |
| Rotating (`test_web_*`, `test_cli_ui`, `test_server_surrogate`, `test_sqlite_store_id_mismatch`, …) | `sqlite3.Connection`: `with sqlite3.connect()` commits but never closes, and GC blames a later test | `tests/test_sqlite_store_id_mismatch.py:16`, `tests/test_sqlite_store.py:103` | test |

Checked while planning:
- These are the only two `.launched(` call sites.
- The only `sqlite3.connect` in src (`sqlite_db.py:13`) already uses `closing(...)`.
- No DeprecationWarning appears today, and the suite configures no `filterwarnings`.
- No tracked script or agent prompt uses a heredoc. The one shell script (`.claude/hooks/ruff-gate.sh`) has none, and
  AGENTS.md already documents the trap.
- No test asserts the repo's README or AGENTS.md text.

Goal: the suite is clean under `-W error`, and the gate fails on new deprecations, new resource leaks, and a dirty tree
after the tests.

## Decisions
1. **The clean-tree guard runs in CI only, through a script.** It is not in factory's own task gate and not in the
   local AGENTS.md gate.
   - **Not the task gate:** AGENTS.md says a `uv.lock` written in a task worktree is expected, and `gate.py` cleans
     it up.
   - **Not the local gate:** plan files and `docs/todo.md` stay untracked during normal work, so a local check would
     always fail. A pytest session hook was rejected for the same reason (other sessions write files mid-run).
   - **The script:** `orchestrator/scripts/check_clean_tree.py` runs `git status --porcelain --untracked-files=all`,
     prints each dirty path, and exits 1 if any are found.
   - **In CI:** it runs after `pytest` with `if: ${{ !cancelled() }}`, so a failing run still reports a dirty tree.
     `uv sync --locked` runs before the tests, so it cannot catch a test that writes `uv.lock`.
2. **The warnings guard is `filterwarnings` in `pyproject.toml`**, with four entries:
   - `error::DeprecationWarning`
   - `error::PendingDeprecationWarning`
   - `error::ResourceWarning`
   - `error::pytest.PytestUnraisableExceptionWarning`

   Verified by a spike on pytest 9.2 / Python 3.14:
   - A leak from `__del__` fails a test only when both of the last two filters are set. Either one alone passes.
   - The `pytest.` category parses in the ini but not as a `-W` flag.
3. **pytest-randomly and pytest-repeat are not added as dependencies.** `uv run --with` keeps `uv.lock` untouched.
4. **Proof per fix:**
   - The command is `uv run --with pytest-repeat pytest -n auto --count 200 -W error <test>`, and it must pass.
   - The two record-failure tests look for their `sleep` marker with `pgrep`, so parallel copies of them would match
     each other. Their 200-run proofs run serially (`-p no:xdist`). The new reaped tests run under `-n auto`.
   - The proof's summary line goes in the commit body.
   - The commit message describes the leak and why GC timing moved the blame. There is no race to explain.
5. **Reds for the test-only fixes are commands, not new tests.** For cycles 3-6 the red is a recorded
   `pytest -W error <file>` failure. Cycle 7's ini filters are the lasting guard.
6. **Latent timing risks are reported, not fixed** (none failed in 22 runs):
   - `pgrep` straight after `kill_tree` (`test_process.py:151`, `test_runner.py:519`). Cycles 1-2 narrow this
     window, because the child is reaped.
   - Tight 0.5–1.5 s timeouts (`test_process.py:46`, `test_runner.py:140/438`, `test_gate.py:599`).
   - The thread-ordering sleep in `test_sqlite_store_update.py:74`.

## Cycles (one commit each, suite green at every commit)
1. **Reap a child whose record failed: `process.py`.**
   - **Red:** `test_a_command_killed_because_its_record_failed_is_reaped`.
     - Monkeypatch `subprocess.Popen` in `factory.process` with a subclass that records its instances.
     - Run with `UnwritableRecords`, and expect `OSError`.
     - Assert the recorded Popen's `returncode is not None`.
     - Run it and confirm it fails before the fix.
   - **Green:** add a context manager `reaped_on_error(process)` in `process.py`. On `BaseException` it calls
     `process.kill()` and then `process.wait()`, then re-raises. `kill()` comes first so the wait cannot hang if
     `kill_tree` failed; it is safe because an unreaped pid cannot be reused. Wrap the `with tracker.launched(...)`
     at `process.py:66` in it.
2. **The same for `SubprocessRunner.run` (`runner.py:81`).** Red test as in cycle 1; green reuses
   `reaped_on_error`.
3. **`test_lock.release`:** use `process.communicate("\n", timeout=10)`.
4. **`test_server_startup`:** use `with subprocess.Popen(...) as leader:`.
5. **`test_cli_wiring` `project` teardown:** `server.terminate()`, then `server.communicate(timeout=30)`. On
   `TimeoutExpired`, `kill()` and then `communicate()`. This also drains stderr.
6. **sqlite:** `with closing(sqlite3.connect(db)) as conn, conn:` at `test_sqlite_store_id_mismatch.py:16` and
   `test_sqlite_store.py:103`.
7. **Warnings guard.**
   - **Soak first:** at least 5 random-order xdist runs and 2 serial random runs with `-W error`, all clean.
     Record the seeds here.
     - Done after cycle 6, all 3342 passed: xdist seeds 464769748, 385399862, 247694717, 740612694, 328951281;
       serial seeds 573075936, 65630464.
   - **Red:** `tests/test_warning_guards.py` runs `sys.executable -m pytest -p no:cacheprovider -p no:randomly
     -c <abs pyproject> --rootdir <tmp>` on a temp test file.
     - The pyproject path is `Path(__file__).parents[1] / "pyproject.toml"`.
     - The env has `PYTEST_ADDOPTS` and `PYTEST_XDIST_*` removed.
     - Parametrise it over a `DeprecationWarning`, a `PendingDeprecationWarning`, and an unclosed file. Each must
       exit nonzero.
   - **Green:** the four filters, then a full-suite run.
8. **Clean-tree guard.**
   - **Red:** `tests/test_check_clean_tree.py` runs the script in a temp git repo. The env has
     `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_SYSTEM=/dev/null` and author/committer names and emails, as in
     `test_cli_wiring.project`. It expects exit 0 on a clean tree, and exit 1 with the path printed for an untracked
     file and for a modified tracked file.
   - **Green:** the script, then the CI step after `pytest`.
9. **Docs.**
   - README Development section:
     - the two guards
     - the hunt command (`uv run --with pytest-randomly pytest -p no:xdist -W error`)
     - `PYTHONTRACEMALLOC=20` for finding where a leak blamed on another test was allocated
     - the known limit: the warnings guard covers only the pytest process, not child Pythons (`factory serve`,
       helper scripts)
   - AGENTS.md: "CI fails if the tests leave the tree dirty".

## Tests touched by user-visible text
None. No output strings change.

## Deviations

- "Stop the CLI test servers and close their pipes" (cycle 5): `test_the_repo_option_names_the_repo_when_the_command_runs_elsewhere` ran 20 times, not 200 (Decision 4), because each run takes about 33s in its real `eval-audit --check-corpus`. The 8 other server tests ran 200 times each (1600 passed).
- "Document the test guards" (cycle 9): AGENTS.md also says how to close what a test opens (`communicate` or `with Popen`, `closing()` for sqlite), and its heredoc gotcha now covers here-strings and the confirmed cause (step 4 of the task: here-strings also fail under nono, found during this work).
- "Document the test guards" (cycle 9): the README hunt command adds `-q -p randomly` and a `--randomly-seed=<n>` replay hint to the plan's `uv run --with pytest-randomly pytest -p no:xdist -W error`, because `-q` hides the seed header and `-p randomly` makes the plugin explicit. The reds for cycles 1, 2, 7 and 8 were run and failed as expected but are not quoted in those commit bodies.
