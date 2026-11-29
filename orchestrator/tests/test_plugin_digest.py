import pytest

from factory.plugin_digest import selection_digest


@pytest.fixture
def plugin(tmp_path):
    root = tmp_path / "p"
    (root / "skills" / "s" / "ref").mkdir(parents=True)
    (root / "skills" / "s" / "SKILL.md").write_text("skill")
    (root / "skills" / "s" / "ref" / "notes.md").write_text("notes")
    (root / "agents").mkdir()
    (root / "agents" / "a.md").write_text("agent")
    return root


def digest(plugin, manifest="p"):
    return selection_digest(manifest, plugin, [plugin / "skills" / "s", plugin / "agents" / "a.md"])


def test_the_same_sources_give_the_same_digest(plugin):
    assert digest(plugin) == digest(plugin)


@pytest.mark.parametrize(
    "change",
    [
        lambda p: (p / "skills" / "s" / "ref" / "notes.md").write_text("notez"),
        lambda p: (p / "agents" / "a.md").write_text("agenT"),
        lambda p: (p / "skills" / "s" / "ref" / "notes.md").rename(p / "skills" / "s" / "ref" / "other.md"),
        lambda p: (p / "skills" / "s" / "extra.md").write_text(""),
    ],
)
def test_a_changed_byte_or_path_gives_a_new_digest(plugin, change):
    before = digest(plugin)
    change(plugin)

    assert digest(plugin) != before


def test_a_changed_manifest_name_gives_a_new_digest(plugin):
    assert digest(plugin, "p") != digest(plugin, "q")


def test_guard_files_outside_the_selection_do_not_count(plugin):
    before = digest(plugin)
    (plugin / "skills" / "unselected").mkdir()
    (plugin / "skills" / "unselected" / "SKILL.md").write_text("x")

    assert digest(plugin) == before


def test_a_symlink_in_a_selected_tree_is_refused(plugin):
    (plugin / "skills" / "s" / "link.md").symlink_to(plugin / "agents" / "a.md")

    with pytest.raises(ValueError, match="symlink"):
        digest(plugin)
