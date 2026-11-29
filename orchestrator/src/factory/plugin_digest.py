"""Identity of plugin directories: their namespace and content digests."""
import hashlib
import json
from collections.abc import Iterable
from pathlib import Path


def plugin_hash(directory: Path) -> str:
    """Sorted relative paths plus bytes of the regular files under a plugin directory."""
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"plugin {directory} contains a symlink: {path}")
        if path.is_file():
            digest.update(str(path.relative_to(directory)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def selection_digest(manifest: str, plugin: Path, sources: Iterable[Path]) -> str:
    """The manifest name plus the sorted relative paths and bytes of the selected files, each source a file or a tree."""
    digest = hashlib.sha256(manifest.encode() + b"\0")
    files = []
    for source in sources:
        for path in (source, *source.rglob("*")) if source.is_dir() else (source,):
            if path.is_symlink():
                raise ValueError(f"plugin {plugin} contains a symlink: {path}")
            if path.is_file():
                files.append(path)
    for path in sorted(files):
        digest.update(str(path.relative_to(plugin)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def manifest_name(directory: Path) -> str:
    """The plugin's namespace: its manifest `name`, else its directory name (spike findings 3 and 4)."""
    try:
        declared = json.loads((directory / ".claude-plugin" / "plugin.json").read_text())
    except (OSError, ValueError):
        return directory.name
    name = declared.get("name") if isinstance(declared, dict) else None
    return name if isinstance(name, str) and name else directory.name
