"""Identity of plugin directories: their namespace and content digests."""
import hashlib
import json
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


def manifest_name(directory: Path) -> str:
    """The plugin's namespace: its manifest `name`, else its directory name (spike findings 3 and 4)."""
    try:
        declared = json.loads((directory / ".claude-plugin" / "plugin.json").read_text())
    except (OSError, ValueError):
        return directory.name
    name = declared.get("name") if isinstance(declared, dict) else None
    return name if isinstance(name, str) and name else directory.name
