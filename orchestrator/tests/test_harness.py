import pytest

from factory.command import RunnerConfig, ToolPolicy
from factory.harness import ClaudeHarness, stripped_env


def test_claude_declares_its_api_key_as_a_secret():
    assert ClaudeHarness().secret_env == ("ANTHROPIC_API_KEY",)


def test_the_stripped_names_include_every_registered_harnesss_secrets(secretive_harness):
    assert {secretive_harness, "ANTHROPIC_API_KEY", "GH_TOKEN", "VIRTUAL_ENV"} <= set(stripped_env())


def tool_flags(**fields) -> dict[str, str]:
    argv = ClaudeHarness().build("p", RunnerConfig(model="sonnet", **fields), "claude").argv
    kept = ("--permission-mode", "--disallowedTools")
    return {flag: argv[argv.index(flag) + 1] for flag in kept if flag in argv}


@pytest.mark.parametrize(("policy", "flags"), [
    (ToolPolicy.UNRESTRICTED, {}),
    (ToolPolicy.READ_ONLY, {"--disallowedTools": "Write Edit NotebookEdit Bash Glob"}),
    (ToolPolicy.READ_ONLY_OFFLINE, {"--disallowedTools": "Write Edit NotebookEdit Bash Glob WebFetch WebSearch"}),
    (ToolPolicy.EDIT_NO_SHELL,
     {"--permission-mode": "acceptEdits", "--disallowedTools": "Bash Bash(git *) Glob NotebookEdit"}),
], ids=lambda value: value if isinstance(value, ToolPolicy) else "")
def test_claude_maps_each_tool_policy_to_its_flags(policy, flags):
    assert tool_flags(tool_policy=policy) == flags


def test_unrestricted_is_the_default_policy():
    assert RunnerConfig(model="sonnet").tool_policy is ToolPolicy.UNRESTRICTED


def test_the_configs_own_denials_follow_the_policys():
    flags = tool_flags(tool_policy=ToolPolicy.READ_ONLY, disallowed_tools=("Extra",))

    assert flags["--disallowedTools"] == "Write Edit NotebookEdit Bash Glob Extra"


def test_the_policys_permission_mode_sits_where_the_configs_would():
    argv = ClaudeHarness().build(
        "p", RunnerConfig(model="sonnet", tool_policy=ToolPolicy.EDIT_NO_SHELL, allowed_tools=("Read",)), "claude"
    ).argv

    assert argv.index("--permission-mode") + 2 == argv.index("--allowedTools")


def test_a_policy_permission_mode_with_a_config_permission_mode_is_refused():
    config = RunnerConfig(model="sonnet", tool_policy=ToolPolicy.EDIT_NO_SHELL, permission_mode="plan")

    with pytest.raises(ValueError, match="permission"):
        ClaudeHarness().build("p", config, "claude")
