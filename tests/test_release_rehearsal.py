import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

import release_orchestrator as orchestrator
from release_orchestrator import RepoConfig, RepoState

SHA = "a" * 40


def run_of(tag, conclusion="success", status="completed"):
    return {
        "display_title": f"Rehearsal of {tag}",
        "status": status,
        "conclusion": conclusion,
        "html_url": f"https://github.test/{tag}",
    }


def plan(key):
    unit = orchestrator.UNITS[key]
    return orchestrator.ReleasePlan(unit, None, None, None, "9.9.9", "bump", [], "")


class GitHub:
    """Answers the calls to `gh` from the runs each repository has for the release commit."""

    def __init__(self, runs):
        self.runs = runs
        self.started = []

    def __call__(self, *args):
        if args[0] == "api":
            repo = args[1].split("/")[2]
            assert f"release.yml/runs?event=workflow_dispatch&head_sha={SHA}&" in args[1]
            return json.dumps({"workflow_runs": self.runs.get(repo, [])})
        assert args[:3] == ("workflow", "run", "release.yml")
        assert args[args.index("--ref") + 1] == "main"
        self.started.append((args[args.index("--repo") + 1], args[-1]))
        return ""


@pytest.fixture
def github(tmp_path):
    """The SDK has no rehearsal yet. The node package and two contracting packages have one."""
    repos = {}
    for name in ("xian-abci", "xian-contracting", "xian-js"):
        workflow = tmp_path / name / ".github/workflows/release.yml"
        workflow.parent.mkdir(parents=True)
        inputs = "" if name == "xian-js" else "    inputs:\n      rehearse_tag:\n"
        workflow.write_text(f"on:\n  workflow_dispatch:\n{inputs}")
        repos[name] = RepoConfig(name, tmp_path / name)
    github = GitHub({})
    with (
        patch.dict(orchestrator.REPOS, repos),
        patch.object(orchestrator, "run_gh", github),
        patch.object(orchestrator, "ensure_prepared"),
    ):
        yield github


KEYS = ("xian-vm-core", "xian-contracting", "xian-js", "xian-abci")
STATES = {
    name: RepoState("main", True, SHA, SHA, 0, 0)
    for name in ("xian-abci", "xian-contracting", "xian-js")
}


def rehearse():
    orchestrator.rehearse_plan([plan(key) for key in KEYS], STATES)


def check():
    orchestrator.ensure_rehearsed([plan(key) for key in KEYS], STATES)


def test_rehearse_starts_one_run_for_each_package_whose_workflow_accepts_it(github):
    rehearse()
    assert github.started == [
        ("xian-technology/xian-contracting", "rehearse_tag=vm-core-v9.9.9"),
        ("xian-technology/xian-contracting", "rehearse_tag=contracting-v9.9.9"),
        ("xian-technology/xian-abci", "rehearse_tag=v9.9.9"),
    ]


def test_the_command_rehearses_the_planned_releases(github, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["release_orchestrator.py", "rehearse"])
    with (
        patch.object(orchestrator, "collect_repo_states", return_value=STATES),
        patch.object(orchestrator, "plan_releases", return_value=[plan("xian-abci")]),
    ):
        orchestrator.main()
        github.runs = {"xian-abci": [run_of("v9.9.9")]}
        orchestrator.main()
    assert len(github.started) == 1
    assert capsys.readouterr().out.splitlines() == [
        "Started: xian-abci v9.9.9",
        "xian-abci v9.9.9 passed its rehearsal",
    ]


def test_rehearse_again_starts_only_what_failed(github):
    github.runs = {
        "xian-contracting": [
            run_of("vm-core-v9.9.9", "failure"),
            run_of("contracting-v9.9.9"),
            run_of("vm-core-v9.9.9"),
        ],
        "xian-abci": [run_of("v9.9.9", None, "in_progress")],
    }
    rehearse()
    assert [tag for _, tag in github.started] == ["rehearse_tag=vm-core-v9.9.9"]


def test_a_release_needs_a_successful_rehearsal_of_every_package(github):
    contracting = [run_of("vm-core-v9.9.9"), run_of("contracting-v9.9.9")]
    github.runs = {"xian-contracting": contracting, "xian-abci": [run_of("v9.9.9")]}
    check()
    github.runs = {"xian-contracting": contracting[:1], "xian-abci": [run_of("v9.9.9", "failure")]}
    with pytest.raises(orchestrator.ReleaseError) as error:
        check()
    message = str(error.value)
    assert "contracting-v9.9.9 has not been rehearsed" in message
    assert "v9.9.9 failed its rehearsal: https://github.test/v9.9.9" in message
    assert "vm-core" not in message
    github.runs["xian-abci"] = [run_of("v9.9.9", None, "queued")]
    with pytest.raises(orchestrator.ReleaseError, match="v9.9.9 is still being rehearsed: https"):
        check()


def test_verify_stops_without_a_rehearsal(github):
    with (
        patch.object(orchestrator, "ensure_github_checks_green"),
        patch.object(orchestrator, "ensure_workflows_green"),
        pytest.raises(orchestrator.ReleaseError, match="rehearse"),
    ):
        orchestrator.verify_plan([plan("xian-abci")], STATES)


def test_the_release_workflow_of_the_stack_accepts_rehearsals():
    root = Path(__file__).absolute().parents[1]
    config = RepoConfig("xian-stack", root)
    with patch.dict(orchestrator.REPOS, {"xian-stack": config}):
        assert orchestrator.takes_rehearsals(orchestrator.UNITS["xian-stack"])
