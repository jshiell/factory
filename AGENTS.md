# Factory

## Verification gate
Run from the repo root; the package, `uv.lock` and `.python-version` live in `orchestrator/`.
- `cd orchestrator && uv run ruff check`
- `cd orchestrator && uv run pytest -q -n auto` (background; see Tests)

## Harnesses
- A harness (`orchestrator/src/factory/harness.py`) builds the agent command and parses its output; `SubprocessRunner` owns launch, timeout, sandbox and records. To add one: implement `Harness`, register it in `HARNESSES`, and set `harness = "<name>"`. It must provide every `Capability`, or startup refuses it. Give it a `default_executable` (used when `agent_executable` is unset), its `secret_env` (env vars it reads secrets from; every registered harness's are stripped from all agent runs and the gate, and their values redacted from evidence), a mapping in `build` for every `ToolPolicy` (stages ask for policies, never tool names), and `plugin_refusal`, which says why a plugin directory may not load (it runs code outside the tool rules) or returns `None`.
- The `harness` setting is not the harness home (`~/.harness`). The prompt checks for an argv prompt live in `harness.check_prompt`; call it from any harness that passes the prompt that way.
- A sandbox (`orchestrator/src/factory/sandbox.py`) turns a `SandboxPolicy` into the argv prefix for a confined run, for both agent runs and the gate. To add one: implement `Sandbox`, register a factory taking the `sandbox_executable` setting (a string, or `None` when unset: use your own default) in `SANDBOXES`, and set `sandbox = "<name>"`. The policy documents today's grants (see the README), including open network; `profile` is a nono profile name that other sandboxes may ignore. `cwd` is the directory the process is launched in (nono ignores it; another sandbox must make it writable). The wrapper must keep the agent in the host pid namespace (`kill_tree` and the process records rely on it), and a sandbox that does not start by exec of a wrapper needs its own fail-closed path (`gate.py` catches `OSError`).
- The eval meta, the shared bundle and `eval-audit --compare` record the harness; a meta without one reads as `claude`.

## Tests
- `cd orchestrator && uv run pytest -q -m smoke` runs a hand-picked subset (26 tests, about 6s) for a quick check while editing. It does not replace the verification gate. Mark a test with `@pytest.mark.smoke` only to cover a core seam (the marker is registered with `--strict-markers` in `pyproject.toml`).
- The full suite takes about 65s with `-n auto` on 8 cores (plain `uv run pytest -q`, which CI uses, is slower) and the tool timeout is 120s. A loaded machine can exceed it, so run it in the background and wait with Monitor; foreground `sleep` is blocked.
- Tests whose child process reads the process records must wait for them: the record is written after the launch (see `tests/slowrecords.py`).
- Tests that inject a nonce must give distinct values (an iterator). A constant nonce hangs the collision loop forever.
- A leaked resource fails the test (see README, "Test guards"): close what a test opens. For a `Popen` with pipes, use `communicate` or `with Popen(...)`, not `wait`. For `sqlite3.connect`, wrap it in `closing()`, because its own `with` only commits.
- CI fails if the tests leave the tree dirty (`orchestrator/scripts/check_clean_tree.py`). Write test output under `tmp_path`, never into the checkout.

## Environment gotchas
- In the nono sandbox, zsh heredocs (`cat <<EOF`) and here-strings (`<<<`) fail: the shell writes them to `/tmp`, which is granted write-only, and cannot read them back. Use Edit/Write instead, and `git commit -F <file>` for a commit message.
- A `uv.lock` that `uv run` writes in a task worktree is expected: the gate cleans the worktree after the tests, so it never reaches the audit or delivery (README, "How agents are kept in check").
- A repo's state (task records included) lives in `<home>/<name>/state`, not in the repo; the home is `FACTORY_HOME`, else `~/.harness`.
- Commits are signed. Check with `git log --show-signature`; don't rely on a subagent's report.
