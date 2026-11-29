from factory.harness import ClaudeHarness, stripped_env


def test_claude_declares_its_api_key_as_a_secret():
    assert ClaudeHarness().secret_env == ("ANTHROPIC_API_KEY",)


def test_the_stripped_names_include_every_registered_harnesss_secrets(secretive_harness):
    assert {secretive_harness, "ANTHROPIC_API_KEY", "GH_TOKEN", "VIRTUAL_ENV"} <= set(stripped_env())
