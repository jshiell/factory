import json
from dataclasses import replace

import pytest

from argvutil import claude_denials, claude_permission_mode
from factory.audit_task import (
    AUDIT_CONFIG,
    MAX_DIFF_BYTES,
    audit_task,
    build_audit_prompt,
)
from factory.command import MAX_PROMPT_BYTES, RunnerConfig
from factory.ledger import Ledger
from factory.review_notes import notes_block
from factory.step import BudgetCapReached, MissingBudget, RunResult
from factory.store import TaskStore
from factory.task import InvalidTransition, Task, TaskState
from factory.worktrees import WorktreeManager, run_git
from gitutil import git
from planted_gitdir import redirect_to_planted_gitdir


def test_the_audit_prompt_carries_the_required_and_optional_rule_when_the_task_has_notes():
    # guard: the heading rides in task.prompt, so the auditor sees it without a change to the audit prompt
    prompt = build_audit_prompt(Task(id="t1", prompt="add mean\n\n" + notes_block(("Recommend (required): x",))), "+d")

    assert "'Recommend (required)' must be handled" in prompt and "'Recommend (optional)' may be skipped" in prompt


def test_audit_prompt_contains_the_task_prompt_and_the_diff_marked_untrusted():
    prompt = build_audit_prompt(Task(id="t1", prompt="add subtract"), "+def subtract(a, b): ...")

    assert "add subtract" in prompt
    assert "+def subtract(a, b): ..." in prompt
    assert "untrusted" in prompt.lower()
    assert not prompt.startswith("-")


@pytest.mark.smoke
def test_audit_config_is_read_only_with_a_verdict_schema_and_a_modest_budget():
    assert AUDIT_CONFIG.allowed_tools == ()
    assert AUDIT_CONFIG.confine is True
    assert claude_denials(AUDIT_CONFIG) == {"Write", "Edit", "NotebookEdit", "Bash", "Glob"}
    assert claude_permission_mode(AUDIT_CONFIG) is None
    assert AUDIT_CONFIG.json_schema["properties"]["verdict"]["enum"] == ["pass", "fail"]
    assert AUDIT_CONFIG.max_turns is not None
    assert 0 < AUDIT_CONFIG.budget_usd < 0.5






def verdict_stdout(verdict="pass", findings=("ok",), cost=0.05, **overrides):
    payload = {"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": cost,
               "structured_output": {"verdict": verdict, "findings": list(findings)}, **overrides}
    return json.dumps(payload)


class AuditRunner:
    def __init__(self, stdout="", exit_code=0, timed_out=False, raises=None, on_run=None):
        self._result = RunResult(stdout, exit_code, timed_out)
        self._raises, self._on_run = raises, on_run
        self.tasks = []

    def run(self, task, config):
        self.tasks.append(task)
        if self._on_run:
            self._on_run()
        if self._raises:
            raise self._raises
        return self._result


@pytest.fixture
def store(tmp_path):
    (tmp_path / "tasks").mkdir()
    return TaskStore(tmp_path / "tasks")


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledger.jsonl")


@pytest.fixture
def verified(repo, store):
    (repo / "proj").mkdir()
    (repo / "proj" / "code.py").write_text("x")
    git(repo, "add", "proj")
    git(repo, "commit", "-q", "-m", "project")
    base = git(repo, "rev-parse", "HEAD")
    (repo / "proj" / "code.py").write_text("y")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    store.save(Task(id="t1", prompt="make y", state=TaskState.VERIFIED, worktree=str(repo), base_sha=base))
    return repo


def audit(store, ledger, runner, config=AUDIT_CONFIG, cap=10):
    return audit_task("t1", store, ledger, runner, config, cap_usd=cap, repo=None)


def test_a_task_that_is_not_verified_is_rejected_before_budget_or_git(repo, store, ledger):
    store.save(Task(id="t1", prompt="p", state=TaskState.AGENT_DONE, worktree="/nonexistent"))
    runner = AuditRunner()

    with pytest.raises(InvalidTransition):
        audit(store, ledger, runner, config=RunnerConfig(model="sonnet"))

    assert runner.tasks == []


def test_missing_budget_or_reached_cap_raises_without_running(verified, store, ledger):
    runner = AuditRunner(verdict_stdout())
    with pytest.raises(MissingBudget):
        audit(store, ledger, runner, config=RunnerConfig(model="sonnet"))
    with pytest.raises(BudgetCapReached):
        audit(store, ledger, runner, cap=0.01)

    assert runner.tasks == []
    assert store.load("t1").state is TaskState.VERIFIED


def test_an_oversized_diff_fails_the_task_without_cost(verified, store, ledger):
    (verified / "proj" / "code.py").write_text("z" * (MAX_DIFF_BYTES + 1))
    git(verified, "add", "-A")
    git(verified, "commit", "-q", "-m", "big")
    runner = AuditRunner(verdict_stdout())

    task = audit(store, ledger, runner)

    assert (task.state, task.failure_reason) == (TaskState.FAILED, "diff_too_large")
    assert runner.tasks == [] and ledger.total() == 0


def save_task_whose_audit_prompt_is_the_given_bytes_over_the_launch_limit(repo, store, over):
    diff = run_git(repo, "diff", "--no-ext-diff", "--no-textconv", store.load("t1").base_sha, "HEAD", "--", "proj")
    overhead = len(build_audit_prompt(Task(id="t1", prompt=""), diff).encode())
    wanted = MAX_PROMPT_BYTES - overhead + over
    store.save(replace(store.load("t1"), prompt="é" * (wanted // 2) + "p" * (wanted % 2)))


def test_a_diff_that_fits_alone_but_overflows_next_to_a_long_task_prompt_fails_the_task_without_cost(
    verified, store, ledger
):
    save_task_whose_audit_prompt_is_the_given_bytes_over_the_launch_limit(verified, store, over=1)
    runner = AuditRunner(verdict_stdout())

    task = audit(store, ledger, runner)

    assert (task.state, task.failure_reason) == (TaskState.FAILED, "diff_too_large")
    assert runner.tasks == [] and ledger.total() == 0


def test_a_diff_that_exactly_fills_the_room_next_to_the_task_prompt_is_audited(verified, store, ledger):
    # guard: the room check is not off by one
    save_task_whose_audit_prompt_is_the_given_bytes_over_the_launch_limit(verified, store, over=0)
    runner = AuditRunner(verdict_stdout())

    task = audit(store, ledger, runner)

    assert task.state is TaskState.AUDITED
    assert len(runner.tasks) == 1


def test_the_runner_gets_the_audit_prompt_but_the_stored_task_keeps_its_own(verified, store, ledger):
    runner = AuditRunner(verdict_stdout())

    audit(store, ledger, runner)

    assert "make y" in runner.tasks[0].prompt and "+y" in runner.tasks[0].prompt
    assert store.load("t1").prompt == "make y"


def test_a_pass_verdict_audits_the_task_and_records_cost_findings_and_sha(verified, store, ledger):
    task = audit(store, ledger, AuditRunner(verdict_stdout("pass", ("fine",), cost=0.07)))

    assert task.state is TaskState.AUDITED
    assert task.audit_findings == ("fine",)
    assert task.audited_sha == git(verified, "rev-parse", "HEAD")
    assert store.load("t1") == task
    assert ledger.total() == pytest.approx(0.07)


def test_a_fail_verdict_fails_the_task_as_audit_rejected_with_findings(verified, store, ledger):
    task = audit(store, ledger, AuditRunner(verdict_stdout("fail", ("skips tests",))))

    assert (task.state, task.failure_reason) == (TaskState.FAILED, "audit_rejected")
    assert task.audit_findings == ("skips tests",)


BAD_OUTPUTS = {
    "malformed": json.dumps({"type": "result", "subtype": "success", "is_error": False,
                             "total_cost_usd": 0.05, "structured_output": {"verdict": "maybe", "findings": []}}),
    "missing": json.dumps({"type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.05}),
    "unparseable": "not json",
    "budget": json.dumps({"type": "result", "subtype": "error_max_budget_usd", "is_error": True,
                          "total_cost_usd": 0.31}),
    "error": json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                         "total_cost_usd": 0.01}),
}


@pytest.mark.parametrize("name", BAD_OUTPUTS)
def test_auditor_infrastructure_failure_leaves_the_task_verified_with_the_reason(verified, store, ledger, name):
    task = audit(store, ledger, AuditRunner(BAD_OUTPUTS[name]))

    assert task.state is TaskState.VERIFIED
    assert task.audit_error
    assert store.load("t1") == task


def test_timeout_and_runner_exception_leave_the_task_verified_and_charge_the_assumed_cost(
    verified, store, ledger
):
    for runner, reason in [(AuditRunner(timed_out=True), "timeout"), (AuditRunner(raises=OSError()), "runner_error")]:
        task = audit(store, ledger, runner)
        assert (task.state, task.audit_error) == (TaskState.VERIFIED, reason)

    assert ledger.total() == pytest.approx(2 * 2 * AUDIT_CONFIG.budget_usd)


def test_a_successful_retry_clears_the_earlier_audit_error(verified, store, ledger):
    audit(store, ledger, AuditRunner(timed_out=True))

    task = audit(store, ledger, AuditRunner(verdict_stdout()))

    assert (task.state, task.audit_error) == (TaskState.AUDITED, None)


def test_a_dirty_worktree_before_the_audit_fails_without_running(verified, store, ledger):
    (verified / "proj" / "stray.txt").write_text("s")
    runner = AuditRunner(verdict_stdout())

    task = audit(store, ledger, runner)

    assert task.failure_reason == "audit_modified_worktree"
    assert runner.tasks == []


@pytest.mark.parametrize("mutation", ["dirty", "commit"])
def test_an_auditor_that_changes_the_worktree_fails_the_task(verified, store, ledger, mutation):
    def tamper():
        (verified / "proj" / "evil.txt").write_text("e")
        if mutation == "commit":
            git(verified, "add", "-A")
            git(verified, "commit", "-q", "-m", "evil")

    task = audit(store, ledger, AuditRunner(verdict_stdout(), on_run=tamper))

    assert (task.state, task.failure_reason) == (TaskState.FAILED, "audit_modified_worktree")
    assert ledger.total() == pytest.approx(0.05)


def test_terminal_audit_failures_clear_an_earlier_audit_error(verified, store, ledger):
    audit(store, ledger, AuditRunner(timed_out=True))
    assert store.load("t1").audit_error == "timeout"

    task = audit(store, ledger, AuditRunner(verdict_stdout("fail", ("no",))))

    assert (task.failure_reason, task.audit_error) == ("audit_rejected", None)


def test_modified_worktree_clears_an_earlier_audit_error(verified, store, ledger):
    audit(store, ledger, AuditRunner(timed_out=True))
    (verified / "proj" / "stray.txt").write_text("s")

    task = audit(store, ledger, AuditRunner(verdict_stdout()))

    assert (task.failure_reason, task.audit_error) == ("audit_modified_worktree", None)


def test_diff_too_large_clears_an_earlier_audit_error(verified, store, ledger):
    audit(store, ledger, AuditRunner(timed_out=True))
    (verified / "proj" / "code.py").write_text("z" * (MAX_DIFF_BYTES + 1))
    git(verified, "add", "-A")
    git(verified, "commit", "-q", "-m", "big")

    task = audit(store, ledger, AuditRunner(verdict_stdout()))

    assert (task.failure_reason, task.audit_error) == ("diff_too_large", None)


def test_audit_costs_are_recorded_under_the_audit_stage(verified, store, ledger):
    audit(store, ledger, AuditRunner(timed_out=True))
    audit(store, ledger, AuditRunner(verdict_stdout()))

    assert [e["stage"] for e in ledger.entries()] == ["audit", "audit"]


def test_a_rewritten_dot_git_fails_the_audit_before_its_diff_reaches_an_auditor(repo, store, ledger, tmp_path):
    (repo / "proj").mkdir()
    (repo / "proj" / "code.py").write_text("x")
    git(repo, "add", "proj")
    git(repo, "commit", "-q", "-m", "project")
    worktree, base = WorktreeManager(repo, tmp_path / "wt").create("t1")
    (worktree / "proj" / "code.py").write_text("the real change")
    git(worktree, "commit", "-q", "-am", "Task t1")
    store.save(Task(id="t1", prompt="p", state=TaskState.VERIFIED, worktree=str(worktree), base_sha=base))
    redirect_to_planted_gitdir(worktree, tmp_path, clone_of=repo)  # at base: its diff would show nothing
    runner = AuditRunner(verdict_stdout())

    task = audit_task("t1", store, ledger, runner, AUDIT_CONFIG, cap_usd=10, repo=repo)

    assert (task.state, task.failure_reason) == (TaskState.FAILED, "worktree_mismatch")
    assert runner.tasks == []


def commit_file(repo, path, content):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"add {path}")


def test_a_change_outside_the_project_reaches_the_auditor(verified, store, ledger):
    commit_file(verified, "README.md", "outside the project\n")
    runner = AuditRunner(verdict_stdout())

    audit(store, ledger, runner)

    assert "+outside the project" in runner.tasks[0].prompt


# Guard (starts green): `.factory/` changes never pass the gate, and the auditor never sees them either.
@pytest.mark.parametrize("path", [".factory/notes.txt", ".FACTORY/notes.txt"])
def test_guard_a_change_under_the_factory_dir_does_not_reach_the_auditor(verified, store, ledger, path):
    commit_file(verified, path, "factory state\n")
    runner = AuditRunner(verdict_stdout())

    audit(store, ledger, runner)

    assert "factory state" not in runner.tasks[0].prompt and "+y" in runner.tasks[0].prompt
