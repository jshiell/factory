# Plan 100: select individual plugin skills and agents per stage

## Goal
Let a stage use some skills or agents from a plugin rather than the whole plugin, enforced by what the agent can
load, not by deny rules. Prerequisite for the todo item "ui to change stage configuration" (no UI here).

## Decisions
Agreed with the user:
- **Option A, a generated plugin per stage:** the factory copies only the selected skills and agents into a plugin
  it builds, and passes that plugin instead of the source. Option B (`--disallowedTools Skill(...)`) was rejected:
  a denied skill stays listed, `/plugin:skill` as the prompt runs it anyway, and its files stay readable.
- **Skills and agents** are both selectable.
- **The plugin check stays on the whole source plugin:** a selection from a plugin `plugin_refusal` refuses is
  refused, as listing that plugin is today.
- **Copied once, at context build** (not per run). Edits to a source skill need a `serve` restart, as settings do.
- Claude Code's built-in skills (`code-review`, `simplify`, ...) are out of scope; a separate plan.
- `docs/todo.md` stays untracked; step 8 edits it but does not commit it.

From the plan review (recommended, folded in):
- **Location:** `<home>/<name>/stage-plugins/` (`state_dir.parent`), not under `state_dir`, which
  `Settings.private_dirs` and the README promise is never granted. Outside every private dir and the worktree, so
  the sandbox read grant needs no change.
- **Clash check by manifest name:** the namespace is the manifest name (spike finding 3), so a selection from
  plugin `p` is refused when any whole plugin for that stage (global `plugins`, that stage's `stage_plugins`, and
  for `plan` the built-in grilling plugin) has the same manifest name. That two same-named plugins clash is
  **unverified** (step 0 spikes it); the rule only refuses, so it is safe either way.
- **Digest before copying:** the key is computed from the sources (manifest name plus the selected files' relative
  paths and bytes), so a CLI call whose copy exists only stats and hashes; it copies nothing.

## Repository changes since the draft (plan 101, `3ded387..159e7b5`)
Checked against the plan; the cited lines (`runner.py:64`, `README.md:106`, `cli/__init__.py:238`) are unchanged.
What applies here:
- **Warnings fail tests** (`pyproject.toml` `filterwarnings`: `DeprecationWarning`, `PendingDeprecationWarning`,
  `ResourceWarning`, `PytestUnraisableExceptionWarning`). `assemble` and its tests must close every file they open
  (`Path.read_text`/`read_bytes`/`write_text`, or `with open`), and must not leave a temp dir behind on an error
  path (`try`/`finally` around the temp copy). The `RefusingHarness`/`plugin_refusal` path reads manifests and
  frontmatter: no new leak there either.
- **CI fails on a dirty tree** (`scripts/check_clean_tree.py`). Every test that assembles uses a `tmp_path` home
  and state dir, never `~/.harness` or the checkout. The step 0 spike runs in the scratchpad.
- **Heredocs and here-strings fail in nono:** commit with `git commit -F <file>` (message file in the scratchpad).
- **Existing `build_context` callers:** `tests/test_context_store_wiring.py:9` and `tests/test_harness_wiring.py:128`
  build `Settings` directly with no selections, so the step 5 no-op test covers them. Step 6's red goes in
  `test_context_store_wiring.py`. Because tests build `Settings` with any `state_dir`, the location is
  `settings.state_dir.parent / "stage-plugins"` (`<home>/<name>/stage-plugins` in production).
- The plan stays number 100: it was drafted before plan 101 landed.

## Spike findings (Claude Code 2.1.332, Haiku, `--setting-sources ""`; scratchpad `skillspike/run.sh`, `run2.sh`)
1. `--disallowedTools Skill(p:s)` blocks the model's call (a permission denial) but not a prompt of `/p:s`, and the
   denied skill is still listed. (Why option B was rejected.)
2. Under `--setting-sources ""` no `~/.claude/skills` skill is listed; Claude Code's 13 built-in skills are.
3. A plugin directory named `renamed-dir` with `.claude-plugin/plugin.json` `{"name": "spikeplug"}` and only
   `skills/alpha` and `agents/scout.md`: lists `spikeplug:alpha` and agent `spikeplug:scout` only; `alpha` runs;
   `spikeplug:scout` runs as a subagent; `/spikeplug:beta` is "not installed". So the namespace comes from the
   manifest name, not the directory, and a generated copy keeps the source's manifest-name namespace.

Step 0 (`skillspike/run3.sh`, same setup, one run each):
4. A plugin directory `nomani` with no `.claude-plugin/plugin.json` lists `nomani:gamma`, and `/nomani:gamma` runs:
   the namespace falls back to the directory name.
5. A skill directory `delta` whose frontmatter says `name: delta-fm` is listed as `fm:delta (fm:delta-fm)`, and
   both `/fm:delta` and `/fm:delta-fm` run it. An agent file `ranger.md` whose frontmatter says `name: ranger-fm` is
   listed as `fm:ranger-fm` only: an agent's name is its frontmatter `name`, not its filename.
6. Two `--plugin-dir`s `dup1` and `dup2`, both with manifest name `dup`, list `dup:one` and `dup:two`, and both run:
   same-named plugins merge into one namespace; neither is dropped.

## Design
- **Settings** (`settings.py`): two new tables, `[stage_skills]` and `[stage_agents]`, keyed by stage (`_STAGES`:
  plan, review, implement, audit), each a non-empty list of unique `"<plugin>:<name>"` strings, with raw fields
  `stage_skills` and `stage_agents` on `Settings` (`**typed` is splatted into it). `<plugin>` passes
  `_plugin_names_ok`; `<name>` is non-empty, has no `/`, `\`, `:` and is not `.` or `..`. Both tables merge per
  stage like `stage_plugins` (added to `_KNOWN`, `_typed`, `_merged`; repo list replaces the global one, so a
  global selection that clashes with a repo `stage_plugins` entry is fixed only by overriding the table:
  documented). Resolution in `load_repo_settings`, after the harness is known, checks each entry, with errors
  naming the stage and entry:
  - the plugin directory exists under `<home>/_shared/plugins` (a symlinked plugin root is allowed, as for whole
    plugins) and `harness.plugin_refusal` passes (existing sentence "plugin {name} is refused: ...");
  - `skills/<name>` is a real directory (not a symlink) holding a regular `SKILL.md`, or `agents/<name>.md` is a
    regular file, not a symlink;
  - no whole plugin for that stage has the same manifest name (see Decisions).
  Result: `Settings.stage_selections: dict[str, tuple[Selection, ...]]`; `Selection` is a frozen dataclass
  (`plugin: str`, `kind: "skill" | "agent"`, `name: str`, `source: Path`). Loading writes nothing.
- **Digest** (`plugin_digest.py`): `plugin_hash` moves here from `audit_eval.py` (which imports it), plus a
  `selection_digest(manifest_name, files)` over the sources. Its `ValueError` on a symlink becomes `SettingsError`.
- **Assembly** (new `stage_plugins.py`, `assemble(settings) -> Settings`): no selections → returns `settings`
  unchanged and writes nothing. Otherwise, per stage and per plugin with selections (a skill and an agent from one
  plugin in one stage give one plugin):
  - `final = <home>/<name>/stage-plugins/<digest>/<plugin>`. If `final` is a directory, reuse it.
  - Else copy into `<home>/<name>/stage-plugins/.tmp-<random>/<plugin>`: `.claude-plugin/plugin.json`
    `{"name": <source manifest name, else the directory name>}`, the selected `skills/<name>/` trees
    (`copytree(symlinks=True)` after refusing any symlink in the tree, so exec bits are kept) and
    `agents/<name>.md` (`copy2`). Run `harness.plugin_refusal` on the copy (a source edited after loading).
    `mkdir(<digest>, exist_ok=True)`, then `os.rename` to `final`; on `OSError` with `final` a directory (another
    process won), delete the temp copy and reuse `final`.
  - Any other `OSError` becomes `SettingsError` naming the directory, so `_load_repos` and `_repo_context` report
    it as a settings error and `serve` keeps the other repos.
  - Returns `settings` with each `final` appended to that stage's `stage_plugin_dirs`, so `stage_config`, the
    fixer (shares `implement`), the sandbox read grant (`runner.py:64`), eval plugin hashes (`audit_eval.py:148`)
    and `shareable_meta` names all follow. The same content selected in two stages is one path, which
    `dict.fromkeys` deduplicates.
- **Wiring:** `build_context` (`cli/__init__.py:238`) calls `assemble` first and builds the context from the
  result, so the CLI, `serve` and `eval-audit --stage-config` (`server.py:377`, reads `ctx.settings`) all see it.
- The generated layout is Claude's plugin layout, like the `plugins` capability today (plan 99 known limit); no new
  harness method.

## Increments (TDD; suite green at every commit)
0. **Spike** (no commit; results into the Spike findings above and `docs/spike-findings.md` in step 8): with Haiku,
   (a) a plugin with no manifest: is its namespace the directory name; (b) a skill directory and an agent file
   whose frontmatter `name` differs from the directory/filename: which is used; (c) two `--plugin-dir`s with one
   manifest name: what loads. If (a) is not the directory name, drop the fallback and refuse a manifest-less
   source; if (b) is the frontmatter, select by the directory/filename still but document it.
1. **Move `plugin_hash` to `plugin_digest.py`.** Refactor; `test_audit_eval.py` and `test_audit_share.py` guard.
2. **Parsing.** Add the fields and table handling. Red: shape tests parametrised over both keys
   (`stage_skills = "x"`, a non-list value, unknown stage, empty list, duplicates, no colon, `p:`, `:s`, `../p:s`,
   `p:a/b`, `p:a\b`, `p:s:t`, `p:.`, `p:..`) raise `wrong type for setting: <key>`; a valid table loads raw.
   Guard: per-stage merge for both keys, mirroring the `stage_plugins` merge test.
3. **Resolution into `stage_selections`.** Red, one per check: missing plugin dir; refused plugin
   (`RefusingHarness`); missing `SKILL.md`; missing agent file; symlinked `SKILL.md`; symlinked `skills/<n>`;
   symlinked `agents/<n>.md`; manifest-name clash with `plugins`; with that stage's `stage_plugins`; with a whole
   plugin whose directory differs but manifest name matches; `grilling` selected for `plan`. Guards: another
   stage's `stage_plugins` is allowed; a skill and an agent from one plugin resolve; loading creates no
   `stage-plugins` directory.
4. **`selection_digest`.** Red: same sources → same digest; a changed byte, path or manifest name → a new one.
5. **`assemble`.** Red, each on a temp home:
   - no selections → same settings, nothing written;
   - copies only the selection: manifest named after the source manifest (directory name when none, per step 0),
     byte-equal files, a skill script's exec bit kept; an agent copies only `agents/<name>.md`;
   - a skill and an agent from one plugin in one stage → one generated plugin;
   - the same selection twice reuses `final` and leaves no `.tmp-` dir;
   - two source plugins with the same content and manifest name get `<d>/a` and `<d>/b`;
   - `final` created between copy and rename (monkeypatched `os.rename` that creates it first) → reused, no error,
     temp removed;
   - a symlink inside a selected tree → `SettingsError`;
   - a copy the harness refuses (`RefusingHarness`) → `SettingsError`;
   - an unwritable `stage-plugins` parent → `SettingsError` naming it;
   - generated dirs are appended after that stage's existing `stage_plugin_dirs`;
   - every error case leaves no `.tmp-` dir (the suite's `ResourceWarning` filter covers unclosed files).
6. **Wiring.** Red: `build_context(settings, repo).settings.stage_plugin_dirs["review"]` ends with a generated
   directory. Guards: a `shareable_meta` unit test in `test_audit_share.py` (plugin dirs
   `[<home>/<name>/stage-plugins/<d>/p, <home>/_shared/plugins/q]` give names `p`, `q`); the `ClaudeHarness` argv
   has a matching `--plugin-dir`; the fixer gets `implement` selections.
7. **Template.** `init_config.TEMPLATE` gains a prose comment and two valid, regex-skipped lines (the test at
   `test_init_config.py:31` needs `# ` followed directly by `[` or a word character):
   `#  [stage_skills]` and `#  audit = ["my-plugin:my-skill"]` (a stage with no `stage_plugins` example, so both
   examples can be enabled together). Red: a new test loads that example, uncommented, against a fixture skill.
8. **Docs:** README Plugins paragraph (`README.md:106`): the two tables, copy at startup and the restart rule, the
   location, the whole-plugin check, the manifest-name clash rule and the merge consequence, that names are
   `<manifest name>:<name>`, that an eval comparing a selected `p` with a whole `p` reports a differing hash under
   one name, and Known limits. `docs/spike-findings.md`: all findings, labelling one-run results.
   `docs/todo.md` (not committed): built-in skills denial; pruning old digests and `.tmp-` leftovers.
9. **Gate:** `uv run ruff check`, full suite in the background with `-n auto`, `verify` skill, then `audit-commits`.

## Inventory (tests that pin what this plan touches; all stay green, none edited)
- `tests/test_settings.py:387-420` (plugins), `:427-507` (`stage_plugins` parsing, merge, resolution, refusal),
  `:580` (`RefusingHarness`, reused).
- `tests/test_stages.py:474-499` (plugin dir order and per-stage plugins).
- `tests/test_server_eval.py:72,219` (stage-config eval with `stage_plugin_dirs`).
- `tests/test_audit_eval.py` (`plugin_hash`, guard for step 1).
- `tests/test_audit_share.py` (`shareable_meta` names plugins by directory name; the generated dir's basename is the
  plugin name).
- `tests/test_context_store_wiring.py:9`, `tests/test_harness_wiring.py:128` (call `build_context` with no
  selections; must write nothing).
- `tests/test_warning_guards.py` (filters stay; nothing here changes them).
- `tests/test_init_config.py:25-40` (template written verbatim; commented examples are valid settings).
- Strings reused, not changed: `wrong type for setting: stage_plugins`, `plugin directory not found`,
  `plugin {name} is refused`. New and unpinned: `wrong type for setting: stage_skills` / `stage_agents`.

## Known limits (recorded in the README)
- A selected skill gets only its own directory: files it reaches elsewhere in the plugin (shared scripts,
  `../references`) are missing, and an agent whose frontmatter names an unselected skill gets an unknown skill.
- Diagnosis (`diagnose`) has no stage entry and gets global plugins only, as today.
- Old digests and crash-left `.tmp-` dirs under `<home>/<name>/stage-plugins/` are never removed.
- `plugin_hash` ignores file modes, so a reused copy keeps the modes it was built with.
- Claude Code's built-in skills are always available (separate plan).
- The generated layout is Claude's plugin format.
- Only `skills/<name>/SKILL.md` and `agents/<name>.md` are selectable; custom component paths in a manifest are
  ignored, and the generated manifest carries only `name`.

## Risks
- `build_context` now writes on startup when there are selections; failures surface as `SettingsError` for that
  repo only.
- A source edited while `serve` runs is not seen until restart (documented).

## Deviations
- Step 0 (no commit; recorded with the plan commit for step 1): finding 6 shows same-named plugins merge rather
  than clash. The manifest-name refusal stays, with a new reason: a whole plugin already gives the stage every
  skill and agent under that name, so a selection beside it would select nothing and only hide the mistake.
  Finding 5: agents are still selected by filename (`agents/<name>.md`, the file that is copied); the README says
  the agent is then called by its frontmatter `name`.
- Step 3 (`1b7fe61`): `manifest_name(directory)` (manifest `name`, else the directory name) lives in
  `plugin_digest.py`, which the plan named only for digests, because `settings.py` and assembly both need it.
  `settings.py` imports `GRILLING_PLUGIN_DIR` from `plan_task.py` (no import cycle). Also refuses a symlinked
  `skills` or `agents` directory, which the plan's per-file checks implied but did not list.
- Step 7: the plan says the two template examples can be enabled together, but the template's global
  `plugins = ["my-plugin"]` loads `my-plugin` whole for `audit` too, so enabling every example would trip the
  manifest-name check. The lines are as planned; the prose says a stage may not also load the plugin whole, and the
  new test loads the `[stage_skills]` example on its own.
- Step 4 (`d1e4f65`): `selection_digest(manifest, plugin, sources)` takes the source plugin root too, which the
  plan's `(manifest_name, files)` left out: the digest hashes paths relative to it.
