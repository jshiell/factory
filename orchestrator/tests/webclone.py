"""A fake clone runner for the web tests."""
from pathlib import Path
from types import SimpleNamespace


class FakeGh:
    """Stands in for the clone runner: records each call and creates the checkout like a real clone."""

    def __init__(self, returncode=0, stderr=""):
        self.returncode, self.stderr, self.calls = returncode, stderr, []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        if argv[0] == "git":
            return SimpleNamespace(returncode=0, stdout="https://github.com/owner/repo.git\n")
        destination = Path(argv[4])
        destination.parent.mkdir(parents=True, exist_ok=True)
        if self.returncode == 0:
            destination.mkdir()
        return SimpleNamespace(returncode=self.returncode, stderr=self.stderr)
