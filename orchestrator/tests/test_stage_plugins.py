import json
import os
import shutil
import stat

import pytest

from factory import stage_plugins
from factory.harness import HARNESSES
from factory.settings import Selection, Settings, SettingsError
from factory.stage_plugins import assemble


@pytest.fixture
def home(tmp_path):
    return tmp_path / "fh"


@pytest.fixture
def shared(home):
    return home / "_shared" / "plugins"


def skill(shared, plugin, name, body="skill"):
    directory = shared / plugin / "skills" / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text(body)
    return Selection(plugin, "skill", name, directory)


def agent(shared, plugin, name, body="agent"):
    path = shared / plugin / "agents" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    return Selection(plugin, "agent", name, path)


def settings_with(home, selections, **overrides):
    project = home / "proj"
    return Settings(project / "repo", project / "state", project / "worktrees", stage_selections=selections, **overrides)


def generated_root(home):
    return home / "proj" / "stage-plugins"


def leftovers(home):
    return list(generated_root(home).glob(".tmp-*")) if generated_root(home).exists() else []


def test_no_selections_return_the_same_settings_and_write_nothing(home):
    settings = settings_with(home, {})

    assert assemble(settings) is settings
    assert not home.exists()


def test_only_the_selected_skill_is_copied_under_the_source_manifest_name(home, shared):
    chosen = skill(shared, "p", "s")
    (chosen.source / "run.sh").write_text("#!/bin/sh\n")
    (chosen.source / "run.sh").chmod(0o755)
    skill(shared, "p", "other")
    agent(shared, "p", "unchosen")
    (shared / "p" / ".claude-plugin").mkdir()
    (shared / "p" / ".claude-plugin" / "plugin.json").write_text('{"name": "named", "description": "x"}')

    [plugin] = assemble(settings_with(home, {"review": (chosen,)})).stage_plugin_dirs["review"]

    assert plugin.parent.parent == generated_root(home)
    assert plugin.name == "p"
    assert json.loads((plugin / ".claude-plugin" / "plugin.json").read_text()) == {"name": "named"}
    assert sorted(str(p.relative_to(plugin)) for p in plugin.rglob("*") if p.is_file()) == [
        ".claude-plugin/plugin.json", "skills/s/SKILL.md", "skills/s/run.sh",
    ]
    assert (plugin / "skills" / "s" / "SKILL.md").read_bytes() == (chosen.source / "SKILL.md").read_bytes()
    assert (plugin / "skills" / "s" / "run.sh").stat().st_mode & stat.S_IXUSR


def test_a_source_without_a_manifest_is_named_after_its_directory(home, shared):
    [plugin] = assemble(settings_with(home, {"review": (agent(shared, "p", "a"),)})).stage_plugin_dirs["review"]

    assert json.loads((plugin / ".claude-plugin" / "plugin.json").read_text()) == {"name": "p"}
    assert sorted(str(p.relative_to(plugin)) for p in plugin.rglob("*") if p.is_file()) == [
        ".claude-plugin/plugin.json", "agents/a.md",
    ]


def test_a_skill_and_an_agent_from_one_plugin_give_one_generated_plugin(home, shared):
    selections = (skill(shared, "p", "s"), agent(shared, "p", "a"))

    [plugin] = assemble(settings_with(home, {"review": selections})).stage_plugin_dirs["review"]

    assert (plugin / "skills" / "s" / "SKILL.md").is_file()
    assert (plugin / "agents" / "a.md").is_file()


def test_the_same_selection_again_reuses_the_generated_plugin(home, shared):
    settings = settings_with(home, {"review": (skill(shared, "p", "s"),)})
    first = assemble(settings).stage_plugin_dirs["review"]
    marker = first[0] / "marker"
    marker.write_text("")

    assert assemble(settings).stage_plugin_dirs["review"] == first
    assert marker.exists()
    assert leftovers(home) == []


def test_a_changed_source_gives_a_new_generated_plugin(home, shared):
    settings = settings_with(home, {"review": (skill(shared, "p", "s"),)})
    first = assemble(settings).stage_plugin_dirs["review"]
    skill(shared, "p", "s", body="changed")

    assert assemble(settings).stage_plugin_dirs["review"] != first


def test_two_sources_with_the_same_content_and_manifest_name_share_a_digest(home, shared):
    for name in ("a", "b"):
        (shared / name / ".claude-plugin").mkdir(parents=True)
        (shared / name / ".claude-plugin" / "plugin.json").write_text('{"name": "same"}')
    selections = {"review": (skill(shared, "a", "s"),), "audit": (skill(shared, "b", "s"),)}

    dirs = assemble(settings_with(home, selections)).stage_plugin_dirs

    assert dirs["review"][0].parent == dirs["audit"][0].parent
    assert (dirs["review"][0].name, dirs["audit"][0].name) == ("a", "b")


def test_a_plugin_another_process_finished_first_is_reused(home, shared, monkeypatch):
    real_rename = os.rename

    def lose_the_race(source, target):
        shutil.copytree(source, target)
        real_rename(source, target)

    monkeypatch.setattr(stage_plugins.os, "rename", lose_the_race)

    [plugin] = assemble(settings_with(home, {"review": (skill(shared, "p", "s"),)})).stage_plugin_dirs["review"]

    assert (plugin / "skills" / "s" / "SKILL.md").is_file()
    assert leftovers(home) == []


def test_a_symlink_in_a_selected_tree_is_refused(home, shared):
    chosen = skill(shared, "p", "s")
    (chosen.source / "link").symlink_to(chosen.source / "SKILL.md")

    with pytest.raises(SettingsError, match="symlink"):
        assemble(settings_with(home, {"review": (chosen,)}))
    assert leftovers(home) == []


class RefusingHarness:
    def plugin_refusal(self, path):
        return f"a feature of {path.name}"


def test_a_copy_the_harness_refuses_is_refused(home, shared, monkeypatch):
    monkeypatch.setitem(HARNESSES, "refusing", RefusingHarness())

    with pytest.raises(SettingsError, match="refused: it carries a feature of p"):
        assemble(settings_with(home, {"review": (skill(shared, "p", "s"),)}, harness="refusing"))
    assert leftovers(home) == []


def test_an_unwritable_project_directory_is_a_settings_error_naming_it(home, shared):
    selections = {"review": (skill(shared, "p", "s"),)}
    (home / "proj").mkdir(parents=True)
    (home / "proj").chmod(0o555)
    try:
        with pytest.raises(SettingsError, match=str(generated_root(home))):
            assemble(settings_with(home, selections))
    finally:
        (home / "proj").chmod(0o755)


def test_generated_plugins_follow_the_stages_whole_plugins(home, shared):
    whole = shared / "whole"
    settings = settings_with(home, {"review": (skill(shared, "p", "s"),)}, stage_plugin_dirs={"review": (whole,), "audit": (whole,)})

    dirs = assemble(settings).stage_plugin_dirs

    assert dirs["review"][0] == whole
    assert dirs["review"][1].name == "p"
    assert dirs["audit"] == (whole,)
