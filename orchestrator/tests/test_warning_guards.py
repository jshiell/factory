"""The suite's own pytest config turns deprecations and leaked resources into failures."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"

OFFENDERS = {
    "deprecation": "import warnings\nwarnings.warn('old', DeprecationWarning)",
    "pending deprecation": "import warnings\nwarnings.warn('soon', PendingDeprecationWarning)",
    "unclosed file": "open(__file__)",
}


def run_with_the_suite_config(tmp_path, body):
    """Run one test with this project's pytest config, isolated from the outer run's options and workers."""
    (tmp_path / "test_offender.py").write_text(f"def test_offender():\n    {body.replace(chr(10), chr(10) + '    ')}\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS" and not k.startswith("PYTEST_XDIST")}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:randomly", "-c", str(PYPROJECT),
         "--rootdir", str(tmp_path), str(tmp_path / "test_offender.py")],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )


def test_a_clean_test_passes_under_the_suite_config(tmp_path):
    result = run_with_the_suite_config(tmp_path, "pass")

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("offence", OFFENDERS)
def test_a_test_that_raises_the_warning_fails(tmp_path, offence):
    result = run_with_the_suite_config(tmp_path, OFFENDERS[offence])

    assert result.returncode == 1, result.stdout + result.stderr
