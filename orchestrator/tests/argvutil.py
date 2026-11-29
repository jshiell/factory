"""A stage's tool rules as Claude receives them: read from `ClaudeHarness().build`, not from config fields."""
import re

from factory.harness import ClaudeHarness

_RULE = re.compile(r"[^\s(]+(?:\([^)]*\))?")


def _argv(config) -> list[str]:
    return ClaudeHarness().build("p", config, "claude").argv


def _flag_value(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv else None


def claude_denials(config) -> set[str]:
    """The tool rules Claude is told to deny; a rule like `Bash(git *)` stays whole."""
    return set(_RULE.findall(_flag_value(_argv(config), "--disallowedTools") or ""))


def claude_permission_mode(config) -> str | None:
    return _flag_value(_argv(config), "--permission-mode")
