import json
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from factory.classify import Outcome, OutcomeKind
from factory.command import (
    MAX_PROMPT_BYTES,
    PromptTooLarge,
    RunnerConfig,
    ToolPolicy,
)
from factory.process import NEUTRAL_STRIPPED_ENV

SANDBOX_PROFILE = "nolabs-ai/claude"


def check_prompt(prompt: str) -> None:
    """What any harness that passes the prompt as one argv string must refuse."""
    if prompt.startswith("-"):
        raise ValueError("prompt must not start with '-'")
    size = len(os.fsencode(prompt))
    if size > MAX_PROMPT_BYTES:
        raise PromptTooLarge(f"prompt is {size} bytes, the limit is {MAX_PROMPT_BYTES}")


class Capability(Enum):
    """What the stages rely on a harness to honour. Every stage needs all of them today: the plan, review and
    audit stages need `json_schema`; the plan stage (grilling is chosen per task) needs `plugins`; every stage
    has a budget; the implementer's shell ban and the read-only stages are tool rules."""

    JSON_SCHEMA = "json_schema"
    PLUGINS = "plugins"
    BUDGET = "budget"
    TOOL_RULES = "tool_rules"


def missing_capabilities(harness: Harness) -> list[Capability]:
    return [capability for capability in Capability if capability not in harness.capabilities]


@dataclass(frozen=True)
class Invocation:
    argv: list[str]
    env: dict[str, str]


class Harness(Protocol):
    """How one agent CLI is started. The runner owns launching, timeout, sandboxing and records."""

    sandbox_profile: str | None
    capabilities: frozenset[Capability]
    default_executable: str
    """The command started when no `agent_executable` is set."""
    secret_env: tuple[str, ...]
    """Environment variables holding this agent's credentials: stripped from every agent run and the gate, whichever
    harness is active, and redacted from evidence."""

    def build(
        self, prompt: str, config: RunnerConfig, executable: str, add_dirs: tuple[str, ...] = ()
    ) -> Invocation: ...

    def parse(self, stdout: str, exit_code: int) -> Outcome: ...

    def plugin_refusal(self, path: Path) -> str | None:
        """Why the plugin at `path` may not be loaded (a feature that runs code outside the tool rules), or None."""
        ...


_READ_ONLY_DENIALS = ("Write", "Edit", "NotebookEdit", "Bash", "Glob")
_CLAUDE_TOOL_RULES: dict[ToolPolicy, tuple[str | None, tuple[str, ...]]] = {
    ToolPolicy.UNRESTRICTED: (None, ()),
    ToolPolicy.READ_ONLY: (None, _READ_ONLY_DENIALS),
    ToolPolicy.READ_ONLY_OFFLINE: (None, (*_READ_ONLY_DENIALS, "WebFetch", "WebSearch")),
    # deny wins over any user allow rule
    ToolPolicy.EDIT_NO_SHELL: ("acceptEdits", ("Bash", "Bash(git *)", "Glob", "NotebookEdit")),
}
"""Each policy as Claude's permission mode and denied tools."""


class ClaudeHarness:
    sandbox_profile = SANDBOX_PROFILE
    capabilities = frozenset(Capability)
    default_executable = "claude"
    secret_env = ("ANTHROPIC_API_KEY",)

    def build(
        self, prompt: str, config: RunnerConfig, executable: str, add_dirs: tuple[str, ...] = ()
    ) -> Invocation:
        check_prompt(prompt)
        policy_mode, policy_denials = _CLAUDE_TOOL_RULES[config.tool_policy]
        if policy_mode is not None and config.permission_mode is not None:
            raise ValueError(f"tool policy {config.tool_policy} sets the permission mode; the config may not set one too")
        permission_mode = policy_mode or config.permission_mode
        disallowed_tools = (*policy_denials, *config.disallowed_tools)
        argv = [executable, "-p", prompt, "--output-format", "json", "--model", config.model]
        argv += ["--setting-sources", ""]
        if config.budget_usd is not None:
            argv += ["--max-budget-usd", str(config.budget_usd)]
        if permission_mode is not None:
            argv += ["--permission-mode", permission_mode]
        if config.allowed_tools:
            argv += ["--allowedTools", " ".join(config.allowed_tools)]
        if config.json_schema is not None:
            argv += ["--json-schema", json.dumps(config.json_schema)]
        if config.append_system_prompt is not None:
            argv += ["--append-system-prompt", config.append_system_prompt]
        if config.max_turns is not None:
            argv += ["--max-turns", str(config.max_turns)]
        if disallowed_tools:
            argv += ["--disallowedTools", " ".join(disallowed_tools)]
        for directory in add_dirs:
            argv += ["--add-dir", directory]
        for directory in config.plugin_dirs:
            argv += ["--plugin-dir", directory]
        return Invocation(argv, {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"})

    def plugin_refusal(self, plugin: Path) -> str | None:
        """Best effort: the plugin features known to run code (hooks, MCP servers); not a proof the plugin is safe."""
        if (plugin / "hooks").exists():
            return "hooks"
        if (plugin / ".mcp.json").exists():
            return ".mcp.json"
        manifest = plugin / ".claude-plugin" / "plugin.json"
        if manifest.is_file():
            try:
                declared = json.loads(manifest.read_text())
            except (OSError, ValueError):
                return "an unreadable plugin.json"
            for key in ("hooks", "mcpServers"):
                if isinstance(declared, dict) and key in declared:
                    return key
        for markdown in (*sorted(plugin.glob("skills/*/SKILL.md")), *sorted(plugin.glob("agents/*.md"))):
            name = markdown.relative_to(plugin).as_posix()
            try:
                declares_hooks = self._frontmatter_declares_hooks(markdown)
            except OSError:
                return f"an unreadable {name}"
            if declares_hooks:
                return f"frontmatter hooks in {name}"
        return None

    @staticmethod
    def _frontmatter_declares_hooks(markdown: Path) -> bool:
        lines = markdown.read_text(errors="replace").splitlines()
        if not lines or lines[0].strip() != "---":
            return False
        for line in lines[1:]:
            if line.strip() == "---":
                return False
            if line.startswith("hooks:"):
                return True
        return False

    def parse(self, stdout: str, exit_code: int) -> Outcome:
        payload = self._parse_result(stdout)
        if payload is None:
            return Outcome(OutcomeKind.UNPARSEABLE, exit_code)
        if payload.get("subtype") == "error_max_budget_usd":
            kind = OutcomeKind.BUDGET_EXHAUSTED
        elif payload.get("is_error") or payload.get("subtype") != "success":
            kind = OutcomeKind.ERROR
        elif payload.get("permission_denials"):
            kind = OutcomeKind.SUCCESS_WITH_DENIALS
        else:
            kind = OutcomeKind.SUCCESS
        return Outcome(
            kind,
            exit_code,
            cost_usd=payload.get("total_cost_usd", 0.0),
            subtype=payload.get("subtype"),
            errors=tuple(payload.get("errors", ())),
            denials=tuple(payload.get("permission_denials", ())),
            structured_output=payload.get("structured_output"),
            result=payload.get("result"),
        )

    @staticmethod
    def _parse_result(stdout: str) -> dict | None:
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, dict) or payload.get("type") != "result":
            return None
        return payload


DEFAULT_HARNESS = "claude"
HARNESSES: dict[str, Harness] = {DEFAULT_HARNESS: ClaudeHarness()}


def stripped_env() -> tuple[str, ...]:
    """The variables no agent or gate may inherit: the neutral ones plus every registered harness's secrets."""
    secrets = (name for harness in HARNESSES.values() for name in harness.secret_env)
    return tuple(dict.fromkeys((*NEUTRAL_STRIPPED_ENV, *secrets)))


def harness_named(name: str) -> Harness:
    return HARNESSES[name]
