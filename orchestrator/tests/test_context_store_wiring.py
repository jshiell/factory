from factory.cli import build_context
from factory.command import RunnerConfig
from factory.digest import plan_digest
from factory.harness import HARNESSES
from factory.settings import Selection, Settings
from factory.stages import fixer_config, stage_config
from factory.task import Task, TaskState


def test_a_listener_on_the_context_store_hears_a_stage_save(tmp_path):
    # guard (green on arrival): the stages and the context share one task store
    ctx = build_context(Settings(tmp_path / "repo", tmp_path / "state", tmp_path / "wts", home=tmp_path / "home"))
    # a plan that no longer matches its digest fails the review stage before any agent runs
    ctx.store.save(Task(id="t1", prompt="p", state=TaskState.PLANNED, goal="g", plan="changed", plan_digest=plan_digest("original")))
    calls = []
    ctx.store.subscribe(lambda: calls.append("saved"))

    ctx.stages["review"]("t1")

    assert calls == ["saved"]


def selected_skill(home, stage):
    source = home / "_shared" / "plugins" / "p" / "skills" / "s"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("skill")
    return {stage: (Selection("p", "skill", "s", source),)}


def context_with(tmp_path, selections):
    project = tmp_path / "home" / "proj"
    settings = Settings(project / "repo", project / "state", project / "wts", home=tmp_path / "home", stage_selections=selections)
    return build_context(settings)


def test_the_context_settings_load_each_stages_generated_plugin(tmp_path):
    ctx = context_with(tmp_path, selected_skill(tmp_path / "home", "review"))

    [generated] = ctx.settings.stage_plugin_dirs["review"]
    assert generated.parent.parent == tmp_path / "home" / "proj" / "stage-plugins"
    assert (generated / "skills" / "s" / "SKILL.md").is_file()


def test_guard_the_agent_is_given_the_generated_plugin(tmp_path):
    ctx = context_with(tmp_path, selected_skill(tmp_path / "home", "review"))
    [generated] = ctx.settings.stage_plugin_dirs["review"]

    config = stage_config(RunnerConfig(model="sonnet"), ctx.settings, "review")
    argv = HARNESSES["claude"].build("prompt", config, "claude").argv

    assert argv[argv.index("--plugin-dir") + 1] == str(generated)


def test_guard_the_fixer_gets_the_implement_stage_selections(tmp_path):
    ctx = context_with(tmp_path, selected_skill(tmp_path / "home", "implement"))

    assert fixer_config(ctx.settings).plugin_dirs == (str(ctx.settings.stage_plugin_dirs["implement"][0]),)
