import io
import re

import pytest

from factory.cli import IO
from factory.init_config import TEMPLATE, ensure_global_config, init_global_config
from factory.settings import load_repo_settings


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("FACTORY_HOME", str(tmp_path / "fh"))
    return tmp_path / "fh"


def run_init():
    out, err = io.StringIO(), io.StringIO()
    return init_global_config(IO(None, out, err)), out.getvalue(), err.getvalue()


def test_init_writes_the_template_into_the_harness_home(harness):
    code, out, _ = run_init()

    assert code == 0
    assert (harness / "factory.toml").read_text() == TEMPLATE
    assert str(harness / "factory.toml") in out


def test_every_commented_example_in_the_template_is_a_valid_global_setting(harness):
    lines = [re.sub(r"^# ", "", line) for line in TEMPLATE.splitlines() if re.match(r"^# (\[\w+\]|\w+ = )", line)]
    assert any(line.startswith("plugins = ") for line in lines)
    assert "[stage_plugins]" in lines
    (harness / "_shared" / "plugins" / "my-plugin").mkdir(parents=True)
    (harness / "factory.toml").write_text("\n".join(lines) + "\n")

    (harness / "proj" / "repo").mkdir(parents=True)

    load_repo_settings(harness, "proj")


def test_the_template_stage_skills_example_selects_a_skill_when_enabled(harness):
    lines = [line[3:] for line in TEMPLATE.splitlines() if line.startswith("#  ")]
    assert lines == ["[stage_skills]", 'audit = ["my-plugin:my-skill"]']
    skill = harness / "_shared" / "plugins" / "my-plugin" / "skills" / "my-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("skill")
    (harness / "factory.toml").write_text("\n".join(lines) + "\n")
    (harness / "proj" / "repo").mkdir(parents=True)

    settings = load_repo_settings(harness, "proj")

    assert [(s.plugin, s.kind, s.name) for s in settings.stage_selections["audit"]] == [("my-plugin", "skill", "my-skill")]


def test_init_refuses_to_overwrite_an_existing_global_config(harness):
    harness.mkdir()
    (harness / "factory.toml").write_text('model = "opus"\n')

    code, out, err = run_init()

    assert code == 1
    assert (harness / "factory.toml").read_text() == 'model = "opus"\n'
    assert str(harness / "factory.toml") in err and out == ""


def test_init_creates_the_shared_plugins_directory(harness):
    run_init()

    assert (harness / "_shared" / "plugins").is_dir()


def test_init_leaves_existing_plugins_alone_when_it_refuses(harness):
    (harness / "_shared" / "plugins" / "keep").mkdir(parents=True)
    (harness / "factory.toml").write_text("")

    run_init()

    assert (harness / "_shared" / "plugins" / "keep").is_dir()


def test_ensure_global_config_writes_the_template_and_plugins_directory_when_missing(harness):
    path = ensure_global_config()

    assert path == harness / "factory.toml"
    assert path.read_text() == TEMPLATE
    assert (harness / "_shared" / "plugins").is_dir()


def test_ensure_global_config_leaves_an_existing_file_alone_and_returns_none(harness):
    harness.mkdir()
    (harness / "factory.toml").write_text('model = "opus"\n')

    assert ensure_global_config() is None
    assert (harness / "factory.toml").read_text() == 'model = "opus"\n'
    assert not (harness / "_shared").exists()
