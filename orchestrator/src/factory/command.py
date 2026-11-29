from dataclasses import dataclass
from enum import StrEnum

# Linux caps one argv string at 131072 bytes including the NUL (measured with /usr/bin/true: 131071 runs, 131072 is E2BIG).
MAX_PROMPT_BYTES = 131_071


class PromptTooLarge(ValueError):
    """The prompt cannot be passed as one argv string."""


class ToolPolicy(StrEnum):
    """What a stage's agent may do, in neutral terms; each harness maps it to its own tool rules."""

    UNRESTRICTED = "unrestricted"
    READ_ONLY = "read-only"
    """Read the repo; no edits, no shell."""
    READ_ONLY_OFFLINE = "read-only-offline"
    """As `READ_ONLY`, and no web access."""
    EDIT_NO_SHELL = "edit-no-shell"
    """Edit files without asking; no shell, whatever the user's allowed tools say."""


@dataclass(frozen=True)
class RunnerConfig:
    model: str
    budget_usd: float | None = None
    permission_mode: str | None = None
    allowed_tools: tuple[str, ...] = ()
    json_schema: dict | None = None
    append_system_prompt: str | None = None
    max_turns: int | None = None
    disallowed_tools: tuple[str, ...] = ()
    confine: bool = False
    plugin_dirs: tuple[str, ...] = ()
    tool_policy: ToolPolicy = ToolPolicy.UNRESTRICTED


