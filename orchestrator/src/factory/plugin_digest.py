"""Content digests of plugin directories."""
import hashlib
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
