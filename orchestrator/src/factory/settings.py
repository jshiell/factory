import ipaddress
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Literal

from factory.gate import in_factory_dir
from factory.harness import DEFAULT_HARNESS, HARNESSES, Harness
from factory.plan_task import GRILLING_PLUGIN_DIR
from factory.plugin_digest import manifest_name
from factory.sandbox import DEFAULT_SANDBOX, SANDBOXES


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Selection:
    """One skill or agent a stage loads from a shared plugin without the rest of it."""
    plugin: str
    kind: Literal["skill", "agent"]
    name: str
    source: Path
    """The skill's directory or the agent's file."""


@dataclass(frozen=True)
class Settings:
    repo: Path
    state_dir: Path
    worktree_root: Path
    project_subdir: str = "."
    test_argv: tuple[str, ...] = ("uv", "run", "pytest", "-q")
    cap_usd: float = 5.0
    gate_timeout_s: float = 120.0
    runner_timeout_s: float = 300.0
    agent_executable: str | None = None
    claude_executable: str | None = None
    """Deprecated: read as `agent_executable`."""
    harness: str = DEFAULT_HARNESS
    sandbox: str = DEFAULT_SANDBOX
    sandbox_executable: str | None = None
    model: str = "sonnet"
    budget_usd: float = 0.5
    allowed_tools: tuple[str, ...] = ()
    max_turns: int = 30
    fix_rounds: int = 2
    server_port: int = 8765
    server_host: str = "127.0.0.1"
    server_allowed_hosts: tuple[str, ...] = ()
    grill: bool = True
    grill_max_rounds: int = 3
    append_system_prompt: str | None = None
    stage_prompts: dict[str, str] = field(default_factory=dict)
    plugins: tuple[str, ...] = ()
    plugin_dirs: tuple[Path, ...] = ()
    stage_plugins: dict[str, tuple[str, ...]] = field(default_factory=dict)
    stage_plugin_dirs: dict[str, tuple[Path, ...]] = field(default_factory=dict)
    stage_skills: dict[str, tuple[str, ...]] = field(default_factory=dict)
    stage_agents: dict[str, tuple[str, ...]] = field(default_factory=dict)
    stage_selections: dict[str, tuple[Selection, ...]] = field(default_factory=dict)
    """`stage_skills` and `stage_agents` resolved to their source files at load."""
    gate_allow_dependency_changes: bool = False
    main_branch: str | None = None
    warnings: tuple[str, ...] = ()
    home: Path | None = None

    @property
    def ledger_path(self) -> Path:
        return self.state_dir / "ledger.jsonl"

    @property
    def gate_cache_dir(self) -> Path:
        return self.state_dir / "gate-cache"

    @property
    def db_path(self) -> Path:
        return self.state_dir / "factory.db"

    @property
    def tasks_dir(self) -> Path:
        return self.state_dir / "tasks"

    @property
    def server_dir(self) -> Path:
        if self.home is None:
            raise SettingsError("no factory home is known, so there is no server directory")
        return self.home / "_server"

    @property
    def token_path(self) -> Path:
        return self.server_dir / "token"

    @property
    def private_dirs(self) -> tuple[str, ...]:
        """Directories the sandbox must never be granted, even indirectly."""
        server = () if self.home is None else (str(self.server_dir),)
        return (str(self.state_dir), *server)


@dataclass(frozen=True)
class GlobalSettings:
    """What the one server needs before any repo is loaded."""

    home: Path
    server_port: int = 8765
    server_host: str = "127.0.0.1"
    server_allowed_hosts: tuple[str, ...] = ()

    @property
    def server_dir(self) -> Path:
        return self.home / "_server"

    @property
    def token_path(self) -> Path:
        return self.server_dir / "token"


BIND_HOSTS = ("127.0.0.1", "0.0.0.0")
_ALWAYS_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "0.0.0.0")
_HOST_NAME = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*")
_NUMERIC_HOST = re.compile(r"[0-9.]+")
_PATH_KEYS = ("repo", "state_dir", "worktree_root", "home")
_STRING_KEYS = ("project_subdir", "agent_executable", "claude_executable", "sandbox_executable", "model", "main_branch", "harness", "sandbox", "server_host")
_PROMPT_KEYS = ("append_system_prompt",)
_STAGES = ("plan", "review", "implement", "audit")
_FLOAT_KEYS = ("cap_usd", "gate_timeout_s", "runner_timeout_s", "budget_usd")
_STRING_LIST_KEYS = ("test_argv", "allowed_tools", "plugins", "server_allowed_hosts")
_INT_KEYS = ("max_turns", "fix_rounds", "server_port", "grill_max_rounds")
_BOOL_KEYS = ("grill", "gate_allow_dependency_changes")
_REMOVED_WATCH_KEYS = ("watch_approvers", "watch_merge", "watch_retry")
_SELECTION_KEYS = ("stage_skills", "stage_agents")
_STAGE_TABLES = ("stage_prompts", "stage_plugins", *_SELECTION_KEYS)
_KNOWN =_PATH_KEYS + _STRING_KEYS + _PROMPT_KEYS + _STAGE_TABLES + _FLOAT_KEYS + _STRING_LIST_KEYS + _INT_KEYS + _BOOL_KEYS


PROJECT_CONFIG = Path(".factory") / "factory.toml"


_FIXED_LAYOUT_KEYS = ("repo", "state_dir", "worktree_root")


def load_repo_settings(home: Path, name: str, config: Path | None = None) -> Settings:
    """Settings for the repo at `<home>/<name>/repo`: the global config under the repo's own, in a fixed layout.

    `config` only moves the repo's own config file; it cannot move the layout.
    """
    project = home / name
    repo = project / "repo"
    path = config or repo / PROJECT_CONFIG
    if config:
        _check_config_outside_editable_area(config, {repo})
        if not config.exists():
            raise SettingsError(f"config file not found: {config}")
    global_path = home / "factory.toml"
    global_layer, global_warnings = _aliased(_global_layer(global_path) if global_path.exists() else {}, global_path)
    if path.exists() and (moved := sorted(set(_read(path)) & set(_FIXED_LAYOUT_KEYS))):
        raise SettingsError(f"{moved[0]} is not allowed in the repo config {path}: the layout is fixed under {project}")
    _check_no_old_layout(repo)
    repo_layer, repo_warnings = _aliased(_layer(path) if path.exists() else {}, path)
    alias_warnings = global_warnings + repo_warnings
    typed = _merged(global_layer, repo_layer)
    typed.pop("home", None)
    harness_name = typed.get("harness", DEFAULT_HARNESS)
    harness = _known_harness(harness_name)
    if alias_warnings and harness_name != "claude":
        raise SettingsError(
            f"claude_executable starts Claude, but the harness is {harness_name!r}; set agent_executable instead"
        )
    state_dir = project / "state"
    _check_no_in_repo_state(repo / ".factory", state_dir)
    settings = replace(
        Settings(repo, state_dir, project / "worktrees"), plugin_dirs=_plugin_dirs(typed.get("plugins", ()), home, harness),
        stage_plugin_dirs={stage: _plugin_dirs(names, home, harness) for stage, names in typed.get("stage_plugins", {}).items()},
        warnings=alias_warnings + _project_subdir_warnings(repo, typed), home=home, **typed,
    )
    _check_project_subdir(settings.project_subdir)
    _check_known(settings)
    return replace(settings, stage_selections=_stage_selections(settings, home, harness))


def _aliased(layer: dict, path: Path) -> tuple[dict, tuple[str, ...]]:
    """The layer with a deprecated `claude_executable` read as `agent_executable`, and the warning saying so."""
    if "claude_executable" not in layer:
        return layer, ()
    if "agent_executable" in layer:
        raise SettingsError(f"{path} sets both agent_executable and claude_executable; keep agent_executable only")
    aliased = {key: value for key, value in layer.items() if key != "claude_executable"}
    aliased["agent_executable"] = layer["claude_executable"]
    return aliased, (f"claude_executable in {path} is deprecated; rename it agent_executable",)


def _known_harness(name: str) -> Harness:
    if name not in HARNESSES:
        raise SettingsError(f"harness {name!r} is unknown; known: {', '.join(sorted(HARNESSES))}")
    return HARNESSES[name]


def _check_known(settings: Settings) -> None:
    if settings.sandbox not in SANDBOXES:
        raise SettingsError(f"sandbox {settings.sandbox!r} is unknown; known: {', '.join(sorted(SANDBOXES))}")
    _check_server(settings.server_host, settings.server_allowed_hosts)


def load_global_settings() -> GlobalSettings:
    path = global_config_path()
    layer = _global_layer(path) if path.exists() else {}
    settings = GlobalSettings(
        home=_harness_home(layer.get("home")),
        **{key: layer[key] for key in ("server_port", "server_host", "server_allowed_hosts") if key in layer},
    )
    _check_server(settings.server_host, settings.server_allowed_hosts)
    return settings


def _check_server(host: str, allowed_hosts: tuple[str, ...]) -> None:
    if host not in BIND_HOSTS:
        raise SettingsError(f"server_host {host!r} is unknown; known: {', '.join(BIND_HOSTS)}")
    _check_allowed_hosts(allowed_hosts)


def _project_subdir_warnings(repo: Path, typed: dict) -> tuple[str, ...]:
    # The default moved from target to the repo root; a repo laid out for the old default should say which it means.
    if "project_subdir" in typed or not (repo / "target").is_dir():
        return ()
    return (
        'project_subdir is unset, so tasks now work at the repo root ("."), but this repo has target/, '
        'the old default: set project_subdir = "target" in .factory/factory.toml to keep working there, '
        'or project_subdir = "." to silence this',
    )


def _check_no_old_layout(toplevel: Path) -> None:
    # A root factory.toml is editable by tasks; only `.factory/` is protected from them.
    if (toplevel / "factory.toml").exists():
        raise SettingsError(
            f"{toplevel / 'factory.toml'} is no longer read: the project config lives in .factory/factory.toml. "
            "Move it with `git mv factory.toml .factory/factory.toml` (or plain `mv` if .factory/ is gitignored)"
        )


def _check_config_outside_editable_area(path: Path, repos: set[Path]) -> None:
    # Tasks may edit the whole repo except `.factory/`, so a config anywhere else in it could be rewritten by a task.
    resolved = path.resolve()
    for repo in repos:
        root = repo.resolve()
        if resolved.is_relative_to(root) and not in_factory_dir(resolved.relative_to(root)):
            raise SettingsError(f"config {path} is inside the repo {repo}; keep it in .factory/ (tasks can edit the rest)")


def _check_no_in_repo_state(factory_dir: Path, state_dir: Path) -> None:
    if state_dir.resolve() == factory_dir.resolve():
        return  # the old state is configured on purpose, state_dir is set to .factory/ itself
    for name in ("factory.db", "token"):
        if (factory_dir / name).exists():
            raise SettingsError(
                f"{factory_dir / name} is old in-repo state, which is no longer read: "
                f"the old files in {factory_dir} (factory.db, token, tasks, ledger) can be moved or deleted; "
                f"state lives in {state_dir}"
            )


def _check_allowed_hosts(hosts: tuple[str, ...]) -> None:
    for position, host in enumerate(hosts):
        problem = _allowed_host_problem(host) or ("is a duplicate" if host in hosts[:position] else None)
        if problem:
            raise SettingsError(f"server_allowed_hosts {host!r} is invalid: {problem}")


def _allowed_host_problem(host: str) -> str | None:
    if host in _ALWAYS_ALLOWED_HOSTS:
        return "this name is already accepted or can never be a Host"
    if not _HOST_NAME.fullmatch(host):
        return "use lowercase letters, digits and hyphens separated by dots, or an IPv4 address (no port, scheme, wildcard, trailing dot or IPv6)"
    if _NUMERIC_HOST.fullmatch(host) and not _is_ipv4(host):
        return "a numeric name must be a full IPv4 address of four octets, 0-255, without leading zeros"
    return None


def _is_ipv4(host: str) -> bool:
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return True


def _global_layer(path: Path) -> dict:
    try:
        return _layer(path, per_repo_allowed=False)
    except SettingsError as error:
        message = str(error)
        raise SettingsError(message if str(path) in message else f"{message} (in {path})") from None


_PER_REPO_KEYS = (
    "repo", "state_dir", "worktree_root", "main_branch",
    "gate_allow_dependency_changes",  # a standing opt-out of a security check: never global
)


_GLOBAL_ONLY_KEYS = ("home", "server_port", "server_host", "server_allowed_hosts")  # one server serves every repo


def _layer(path: Path, per_repo_allowed: bool = True) -> dict:
    values = _read(path)
    if per_repo_allowed and (misplaced := sorted(set(values) & set(_GLOBAL_ONLY_KEYS))):
        raise SettingsError(f"{misplaced[0]} is global-only and not allowed in the repo config {path}")
    if not per_repo_allowed and (misplaced := sorted(set(values) & set(_PER_REPO_KEYS))):
        raise SettingsError(f"{misplaced[0]} is per-repo and not allowed in the global config {path}")
    if removed := [key for key in _REMOVED_WATCH_KEYS if key in values]:
        raise SettingsError(f"{removed[0]} in {path} is no longer read: factory watch was removed; remove it")
    if "gate_allow_outside" in values:
        raise SettingsError(
            f"gate_allow_outside in {path} is no longer read: tasks may now edit the whole repo except .factory/, "
            "so there is nothing outside to allow; remove it"
        )
    unknown = sorted(set(values) - set(_KNOWN))
    if unknown:
        raise SettingsError(f"unknown setting: {unknown[0]}")
    typed = {key: _typed(key, value) for key, value in values.items()}
    base = _relative_base(path)
    for key in _PATH_KEYS:
        if key in typed:
            typed[key] = base / _expanded(key, typed[key])
    return typed


def _relative_base(path: Path) -> Path:
    # `.factory/factory.toml` speaks for the repo it sits in, so its paths are relative to the repo root.
    return path.parent.parent if path.parent.name == ".factory" else path.parent


def _merged(base: dict, override: dict) -> dict:
    merged = {**base, **override}
    for table in _STAGE_TABLES:
        if table in base and table in override:
            merged[table] = {**base[table], **override[table]}
    return merged


def _environment_home() -> Path | None:
    value = os.environ.get("FACTORY_HOME")
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise SettingsError("FACTORY_HOME must be an absolute path")
    return path


def global_config_path() -> Path:
    return (_environment_home() or _default_home()) / "factory.toml"


def _expanded(key: str, value: str) -> Path:
    path = Path(value)
    return path if key == "repo" else path.expanduser()


def _default_home() -> Path:
    if os.environ.get("HOME") == "":
        raise SettingsError("HOME is empty; set FACTORY_HOME or home in factory.toml")
    return Path.home() / ".harness"


def _harness_home(configured_home: Path | None) -> Path:
    return _environment_home() or configured_home or _default_home()


def harness_home() -> Path:
    path = global_config_path()
    configured = _global_layer(path).get("home") if path.exists() else None
    return _harness_home(configured)


def _plugin_dirs(names: tuple[str, ...], configured_home: Path | None, harness: Harness) -> tuple[Path, ...]:
    if not names:
        return ()
    shared = _shared_plugins(configured_home)
    for name in names:
        if problem := _plugin_problem(shared, name, harness):
            raise SettingsError(problem)
    return tuple(shared / name for name in names)


def _shared_plugins(configured_home: Path | None) -> Path:
    return _harness_home(configured_home) / "_shared" / "plugins"


def _plugin_problem(shared: Path, name: str, harness: Harness) -> str | None:
    if not (shared / name).is_dir():
        return f"plugin directory not found: {shared / name}"
    if feature := harness.plugin_refusal(shared / name):
        return f"plugin {name} is refused: it carries {feature}, which runs outside the tool rules"
    return None


def _stage_selections(settings: Settings, configured_home: Path | None, harness: Harness) -> dict[str, tuple[Selection, ...]]:
    """Each stage's selected skills and agents, checked against their source plugins; reads, never writes."""
    shared = _shared_plugins(configured_home)
    resolved: dict[str, list[Selection]] = {}
    for key, kind in (("stage_skills", "skill"), ("stage_agents", "agent")):
        for stage, entries in getattr(settings, key).items():
            for entry in entries:
                plugin, _, name = entry.partition(":")
                try:
                    source = _selection_source(shared, plugin, kind, name, harness)
                    _check_no_whole_plugin_named_like(shared / plugin, _whole_plugins(settings, stage))
                except SettingsError as error:
                    raise SettingsError(f"{key} entry {entry!r} for {stage}: {error}") from None
                resolved.setdefault(stage, []).append(Selection(plugin, kind, name, source))
    return {stage: tuple(selections) for stage, selections in resolved.items()}


def _selection_source(shared: Path, plugin: str, kind: str, name: str, harness: Harness) -> Path:
    if problem := _plugin_problem(shared, plugin, harness):
        raise SettingsError(problem)
    parts = ("skills", name, "SKILL.md") if kind == "skill" else ("agents", f"{name}.md")
    path = shared / plugin
    for depth, part in enumerate(parts, 1):
        path = path / part
        if path.is_symlink():
            raise SettingsError(f"{'/'.join(parts[:depth])} is a symlink in plugin {plugin}")
    if not path.is_file():
        raise SettingsError(f"{'/'.join(parts)} is missing in plugin {plugin}")
    return path.parent if kind == "skill" else path


def _whole_plugins(settings: Settings, stage: str) -> tuple[Path, ...]:
    grilling = (GRILLING_PLUGIN_DIR,) if stage == "plan" else ()
    return (*settings.plugin_dirs, *settings.stage_plugin_dirs.get(stage, ()), *grilling)


def _check_no_whole_plugin_named_like(source: Path, whole_plugins: tuple[Path, ...]) -> None:
    """A whole plugin already gives the stage everything under its name (spike finding 6): a selection beside it is a mistake."""
    name = manifest_name(source)
    for whole in whole_plugins:
        if manifest_name(whole) == name:
            raise SettingsError(
                f"plugin {source.name} has the manifest name {name}, as the whole plugin {whole} loaded for the stage does;"
                " select from it or load it whole, not both"
            )


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text())
    except FileNotFoundError:
        raise SettingsError(f"config file not found: {path}") from None
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"invalid TOML in {path}: {error}") from None


def _typed(key: str, value):
    if key == "stage_prompts":
        if isinstance(value, dict) and set(value) <= set(_STAGES) and all(
            isinstance(text, str) and text for text in value.values()
        ):
            return dict(value)
    elif key == "stage_plugins":
        if isinstance(value, dict) and set(value) <= set(_STAGES) and all(
            isinstance(names, list) and names and all(isinstance(name, str) for name in names) and _plugin_names_ok(names)
            for names in value.values()
        ):
            return {stage: tuple(names) for stage, names in value.items()}
    elif key in _SELECTION_KEYS:
        if isinstance(value, dict) and set(value) <= set(_STAGES) and all(
            isinstance(entries, list) and entries and all(isinstance(entry, str) for entry in entries)
            and len(set(entries)) == len(entries) and all(_selection_ok(entry) for entry in entries)
            for entries in value.values()
        ):
            return {stage: tuple(entries) for stage, entries in value.items()}
    elif key in _PATH_KEYS or key in _STRING_KEYS:
        if isinstance(value, str) and (value or key not in ("main_branch", "agent_executable")):
            return value
    elif key in _PROMPT_KEYS:
        if isinstance(value, str) and value:
            return value
    elif key in _FLOAT_KEYS:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    elif key in _INT_KEYS:
        if isinstance(value, int) and not isinstance(value, bool) and (value >= 0 or key == "max_turns"):
            return value
    elif key in _BOOL_KEYS:
        if isinstance(value, bool):
            return value
    elif isinstance(value, list) and value and all(isinstance(item, str) for item in value) and (key != "plugins" or _plugin_names_ok(value)):
        return tuple(value)
    raise SettingsError(f"wrong type for setting: {key}")


def _plugin_names_ok(names: list[str]) -> bool:
    return len(set(names)) == len(names) and all(
        name not in ("", ".", "..") and "/" not in name and "\\" not in name for name in names
    )


def _selection_ok(entry: str) -> bool:
    """`<plugin>:<name>`, each part a single safe path segment."""
    plugin, colon, name = entry.partition(":")
    return bool(colon) and ":" not in name and _plugin_names_ok([plugin]) and _plugin_names_ok([name])


def _check_project_subdir(subdir: str) -> None:
    path = PurePosixPath(subdir)
    parts = path.parts
    if not subdir:
        raise SettingsError('project_subdir must not be empty; write "." for the repo root')
    if path.is_absolute() or ".." in parts:
        raise SettingsError("project_subdir must be a relative path without '..'")
    if in_factory_dir(path):
        raise SettingsError("project_subdir may not be .factory or inside it; the factory's own files live there")


