import os
import subprocess
import sys
import time

import pytest

from factory.clone_repo import run_with_timeout


def test_a_caller_passing_capture_output_and_text_gets_str_output_and_the_return_code():
    done = run_with_timeout([sys.executable, "-c", "print('out'); import sys; print('err', file=sys.stderr); sys.exit(3)"],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True)

    assert (done.returncode, done.stdout, done.stderr) == (3, "out\n", "err\n")


def test_the_child_runs_with_prompts_disabled():
    done = run_with_timeout([sys.executable, "-c", "import os; print(os.environ['GIT_TERMINAL_PROMPT'], os.environ['GH_PROMPT_DISABLED'])"])

    assert done.stdout == "0 1\n"


GRANDPARENT = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "open(sys.argv[1], 'w').write(str(child.pid))\n"
    "time.sleep(60)\n"
)


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_timeout_kills_the_child_and_its_own_children_then_raises(tmp_path):
    pid_file = tmp_path / "grandchild.pid"

    with pytest.raises(subprocess.TimeoutExpired):
        run_with_timeout([sys.executable, "-c", GRANDPARENT, str(pid_file)], timeout=3)

    assert _gone(int(pid_file.read_text()))
