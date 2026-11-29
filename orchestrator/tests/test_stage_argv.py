"""Characterisation (plan 99): the tool-rule flags every stage's Claude argv carries, and where they sit."""
from dataclasses import replace
from pathlib import Path

import pytest

from factory.audit_task import AUDIT_CONFIG
from factory.diagnose_task import DIAGNOSE_CONFIG
from factory.harness import ClaudeHarness
from factory.plan_task import (
    GRILL_MAX_TURNS,
    GRILL_SCHEMA,
    GRILLING_PLUGIN_DIR,
    PLAN_CONFIG,
)
from factory.review_plan import REVIEW_CONFIG
from factory.settings import Settings
from factory.stages import fixer_config, implementer_config

READ_ONLY_DENIALS = "Write Edit NotebookEdit Bash Glob"
NO_SHELL_DENIALS = "Bash Bash(git *) Glob NotebookEdit"
SCHEMA_FLAGS = ["--json-schema", "--append-system-prompt", "--max-turns", "--disallowedTools"]
BUDGET_FLAGS = ["--output-format", "--model", "--setting-sources", "--max-budget-usd"]


def settings(**fields) -> Settings:
    return Settings(Path("/r"), Path("/s"), Path("/w"), **fields)


def grill_config():
    return replace(PLAN_CONFIG, json_schema=GRILL_SCHEMA, max_turns=GRILL_MAX_TURNS,
                   plugin_dirs=(str(GRILLING_PLUGIN_DIR),))


def tool_shape(config) -> list[tuple[str, str | None]]:
    """The flags in order, with the value kept only for the tool-rule flags."""
    argv = ClaudeHarness().build("p", config, "claude").argv
    kept = {"--permission-mode", "--allowedTools", "--disallowedTools"}
    return [(arg, argv[i + 1] if arg in kept else None) for i, arg in enumerate(argv) if arg.startswith("--")]


def shape(flags, **values):
    return [(flag, values.get(flag.removeprefix("--").replace("-", "_"))) for flag in flags]


@pytest.mark.parametrize("config", [PLAN_CONFIG, REVIEW_CONFIG, AUDIT_CONFIG], ids=["plan", "review", "audit"])
def test_a_read_only_stage(config):
    assert tool_shape(config) == shape(BUDGET_FLAGS + SCHEMA_FLAGS, disallowedTools=READ_ONLY_DENIALS)


def test_a_grill_round():
    assert tool_shape(grill_config()) == shape(
        BUDGET_FLAGS + SCHEMA_FLAGS + ["--plugin-dir"], disallowedTools=READ_ONLY_DENIALS)


def test_diagnose():
    assert tool_shape(DIAGNOSE_CONFIG) == shape(
        BUDGET_FLAGS + SCHEMA_FLAGS, disallowedTools=f"{READ_ONLY_DENIALS} WebFetch WebSearch")


IMPLEMENTER_FLAGS = [*BUDGET_FLAGS, "--permission-mode", "--append-system-prompt", "--max-turns", "--disallowedTools"]


def test_the_implementer():
    assert tool_shape(implementer_config(settings())) == shape(
        IMPLEMENTER_FLAGS, permission_mode="acceptEdits", disallowedTools=NO_SHELL_DENIALS)


def test_the_implementer_with_allowed_tools():
    config = implementer_config(settings(allowed_tools=("Read", "Bash(uv *)")))
    flags = [*BUDGET_FLAGS, "--permission-mode", "--allowedTools", *IMPLEMENTER_FLAGS[5:]]

    assert tool_shape(config) == shape(
        flags, permission_mode="acceptEdits", allowedTools="Read Bash(uv *)", disallowedTools=NO_SHELL_DENIALS)


def test_the_fixer():
    assert tool_shape(fixer_config(settings())) == shape(
        IMPLEMENTER_FLAGS, permission_mode="acceptEdits", disallowedTools=NO_SHELL_DENIALS)
