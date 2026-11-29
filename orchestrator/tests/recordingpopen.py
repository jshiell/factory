import subprocess


def record_popens(monkeypatch) -> list[subprocess.Popen]:
    """Replace subprocess.Popen for this test with a subclass that records every process it launches."""
    launched: list[subprocess.Popen] = []

    class RecordingPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            launched.append(self)

    monkeypatch.setattr(subprocess, "Popen", RecordingPopen)
    return launched


def launched_with(launched: list[subprocess.Popen], marker: str) -> subprocess.Popen:
    """The one recorded process whose argv mentions `marker`."""
    [process] = [p for p in launched if marker in " ".join(map(str, p.args))]
    return process
