from pathlib import Path

from factory.settings import global_config_path

TEMPLATE = '''\
# Global factory settings, applied to every repo under this home.
# A repo's own .factory/factory.toml overrides these key by key.
# Per-repo keys (main_branch, gate_allow_dependency_changes) are not allowed here.
# The server's keys (server_port, server_host, server_allowed_hosts) are allowed only here.
# Uncomment and edit what you want to change.

# harness = "claude"
# agent_executable = "claude"
# sandbox = "nono"
# model = "sonnet"
# budget_usd = 0.5
# cap_usd = 5.0
# max_turns = 30
# fix_rounds = 2
# server_port = 8765
# server_host = "127.0.0.1"
# server_allowed_hosts = ["nas.lan"]
# allowed_tools uses the harness's own tool names (these are Claude's).
# allowed_tools = ["Read", "Grep"]
# append_system_prompt = "Text appended to every stage's system prompt."

# Plugins (skills and agents) to give every stage, by directory name under <home>/_shared/plugins/.
# plugins = ["my-plugin"]

# Per-stage additions: plan, review, implement, audit.
# [stage_prompts]
# implement = "Text appended to the implementer's system prompt."

# Per-stage plugins, added to the global plugins for that stage only.
# [stage_plugins]
# review = ["my-plugin"]

# Per-stage skills ([stage_skills]) and agents ([stage_agents]), chosen one by one as "plugin:name" from a plugin
# under <home>/_shared/plugins/. A stage may not also load that plugin whole. Copied at startup: restart to pick up edits.
#  [stage_skills]
#  audit = ["my-plugin:my-skill"]
'''


def ensure_global_config() -> Path | None:
    """Write the template and the shared plugins directory unless the global config exists; the path written, else None."""
    path = global_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x") as file:
            file.write(TEMPLATE)
    except FileExistsError:
        return None
    (path.parent / "_shared" / "plugins").mkdir(parents=True, exist_ok=True)
    return path


def init_global_config(io) -> int:
    path = ensure_global_config()
    if path is None:
        print(f"{global_config_path()} already exists; not overwriting", file=io.stderr)
        return 1
    print(f"wrote {path}", file=io.stdout)
    return 0
