"""Per-stage plugins holding only the selected skills and agents of a shared plugin (plan 100)."""
import json
import os
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

from factory.harness import HARNESSES, Harness
from factory.plugin_digest import manifest_name, selection_digest
from factory.settings import Selection, Settings, SettingsError


def assemble(settings: Settings) -> Settings:
    """Settings whose stages also load a generated plugin per source plugin they select from."""
    if not settings.stage_selections:
        return settings
    root = settings.state_dir.parent / "stage-plugins"
    harness = HARNESSES[settings.harness]
    dirs = dict(settings.stage_plugin_dirs)
    for stage, selections in settings.stage_selections.items():
        generated = tuple(_generated(root, group, harness) for group in _by_plugin(selections))
        dirs[stage] = (*dirs.get(stage, ()), *generated)
    return replace(settings, stage_plugin_dirs=dirs)


def _by_plugin(selections: tuple[Selection, ...]) -> list[list[Selection]]:
    groups: dict[str, list[Selection]] = {}
    for selection in selections:
        groups.setdefault(selection.plugin, []).append(selection)
    return list(groups.values())


def _source_plugin(selection: Selection) -> Path:
    return selection.source.parent.parent  # skills/<name> or agents/<name>.md


def _generated(root: Path, selections: list[Selection], harness: Harness) -> Path:
    """The generated plugin, keyed by a digest of its sources, so an unchanged selection copies nothing."""
    source = _source_plugin(selections[0])
    name = manifest_name(source)
    try:
        digest = selection_digest(name, source, [selection.source for selection in selections])
    except (OSError, ValueError) as error:
        raise SettingsError(f"cannot select from plugin {source.name}: {error}") from None
    final = root / digest / source.name
    if final.is_dir():
        return final
    try:
        _build(root, final, source, name, selections, harness)
    except OSError as error:
        raise SettingsError(f"cannot build a stage plugin in {root}: {error}") from None
    return final


def _build(root: Path, final: Path, source: Path, name: str, selections: list[Selection], harness: Harness) -> None:
    """Copy into a private temp dir, check the copy, then rename it into place; a concurrent winner is reused."""
    root.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=root))
    try:
        copy = temp / source.name
        _copy(source, name, selections, copy)
        if symlinks := [path for path in copy.rglob("*") if path.is_symlink()]:
            raise SettingsError(f"plugin {source.name} contains a symlink: {symlinks[0].relative_to(copy)}")
        if feature := harness.plugin_refusal(copy):
            raise SettingsError(f"plugin {source.name} is refused: it carries {feature}, which runs outside the tool rules")
        final.parent.mkdir(exist_ok=True)
        try:
            os.rename(copy, final)
        except OSError:
            if not final.is_dir():
                raise
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def _copy(source: Path, name: str, selections: list[Selection], copy: Path) -> None:
    (copy / ".claude-plugin").mkdir(parents=True)
    (copy / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": name}))
    for selection in selections:
        target = copy / selection.source.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        if selection.kind == "skill":
            shutil.copytree(selection.source, target, symlinks=True)
        else:
            shutil.copy2(selection.source, target)
