"""The changelog of a release unit sets its next version and has to be complete."""

import datetime
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

import release_orchestrator as orchestrator

EMPTY = "# Changelog\n\n## Unreleased\n"
OLD = "\n## 0.5.0 - 2026-12-22\n\n### Fixed\n\n- Old.\n"
REFS = dict.fromkeys(("xian-abci", "xian-contracting", "xian-py", "xian-configs"), "a" * 40)


def entries(*groups):
    return EMPTY + "".join(f"\n### {group}\n\n- {group} entry.\n" for group in groups) + OLD


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Checkouts of the CLI and the stack, both released as 0.5.0 and changed since."""
    monkeypatch.setattr(orchestrator, "WORKSPACE_ROOT", tmp_path)
    repos = {name: orchestrator.RepoConfig(name, tmp_path / name) for name in orchestrator.REPOS}
    monkeypatch.setattr(orchestrator, "REPOS", repos)
    monkeypatch.setattr(orchestrator, "latest_tag_for_unit", lambda _: "v0.5.0")
    monkeypatch.setattr(orchestrator, "relevant_changed_files", lambda *_: ["src/a.py"])
    monkeypatch.setattr(orchestrator, "build_stack_manifest_updates", lambda _: {})
    monkeypatch.setattr(orchestrator, "tag_exists", lambda *_: False)
    for name in ("xian-cli", "xian-stack"):
        (tmp_path / name).mkdir()
    (tmp_path / "xian-cli/pyproject.toml").write_text('version = "0.5.0"\n')
    workflow = tmp_path / "xian-cli/.github/workflows/validate.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "".join(
            f"  repository: xian-technology/{name}\n  ref: {'a' * 40}\n  path: {name}\n"
            for name in REFS
        )
    )
    return tmp_path


def plan(key, channel=None):
    skipped = set(orchestrator.UNITS) - {key}
    (found,) = orchestrator.plan_releases({}, prerelease_channel=channel, skip_units=skipped)
    return found


@pytest.mark.parametrize("key", ["xian-cli", "xian-stack"])
@pytest.mark.parametrize(
    ("groups", "channel", "version"),
    [
        (["Fixed"], None, "0.5.1"),
        (["Added", "Fixed"], None, "0.6.0"),
        (["Breaking"], None, "0.6.0"),
        (["Added"], "rc", "0.6.0-rc.1"),
        ([], None, "0.5.1"),
    ],
)
def test_the_changelog_sets_the_next_version(workspace, key, groups, channel, version):
    (workspace / key / "CHANGELOG.md").write_text(entries(*groups))
    assert plan(key, channel).target_version == version


@pytest.mark.parametrize("key", ["xian-cli", "xian-stack"])
def test_a_prepared_release_keeps_its_version(workspace, key):
    root = workspace / key
    (root / "CHANGELOG.md").write_text(entries("Added"))
    found = plan(key)
    assert root / "CHANGELOG.md" in orchestrator.release_changelog.roll(
        found.unit, root, found.target_version
    )
    if key == "xian-cli":
        (root / "pyproject.toml").write_text('version = "0.6.0"\n')
    assert plan(key).target_version == "0.6.0"


def test_a_source_version_below_the_changelog_is_refused(workspace):
    (workspace / "xian-cli/pyproject.toml").write_text('version = "0.5.1"\n')
    (workspace / "xian-cli/CHANGELOG.md").write_text(entries("Added"))
    with pytest.raises(orchestrator.ReleaseError, match="0.5.1 .* changelog asks for 0.6.0"):
        plan("xian-cli")


def test_preparing_a_release_dates_its_entries_once(workspace, monkeypatch):
    root = workspace / "xian-cli"
    changelog = root / "CHANGELOG.md"
    changelog.write_text(entries("Added"))
    plans = {"xian-cli": plan("xian-cli")}
    monkeypatch.setattr(orchestrator, "package_versions", lambda _: {})
    assert orchestrator._sync_repo(root, REFS, plans) == {changelog, root / "pyproject.toml"}
    today = datetime.date.today().isoformat()
    assert f"## Unreleased\n\n## 0.6.0 - {today}\n\n### Added\n" in changelog.read_text()
    assert orchestrator._sync_repo(root, REFS, plans) == set()


def test_a_prerelease_leaves_its_entries_unreleased(workspace):
    root = workspace / "xian-cli"
    (root / "CHANGELOG.md").write_text(entries("Added"))
    assert orchestrator.release_changelog.roll(plan("xian-cli", "rc").unit, root, "0.6.0-rc.1") == (
        set()
    )
    assert (root / "CHANGELOG.md").read_text() == entries("Added")


@pytest.mark.parametrize("channel", [None, "rc"])
@pytest.mark.parametrize("phase", ["prepare_plan", "rehearse_plan", "verify_plan"])
def test_no_phase_continues_while_a_changelog_has_no_entry(workspace, monkeypatch, phase, channel):
    monkeypatch.setattr(orchestrator, "_sync_repo", lambda *_: pytest.fail("prepared"))
    (workspace / "xian-stack/CHANGELOG.md").write_text(entries())
    plans = [plan(key, channel) for key in ("xian-cli", "xian-stack")]
    states = dict.fromkeys(orchestrator.REPOS, orchestrator.RepoState("main", True, "", "", 0, 0))
    with pytest.raises(orchestrator.ReleaseError) as error:
        getattr(orchestrator, phase)(plans, states)
    first, second = str(error.value).splitlines()
    assert first.startswith("xian-cli: CHANGELOG.md: ")
    assert second.startswith("xian-stack: CHANGELOG.md: ")


def test_the_plan_names_a_missing_entry(workspace, capsys):
    orchestrator.print_plan([plan("xian-cli")])
    assert "   changelog: CHANGELOG.md: nothing under Unreleased" in capsys.readouterr().out
    (workspace / "xian-cli/CHANGELOG.md").write_text(entries("Fixed"))
    orchestrator.print_plan([plan("xian-cli")])
    assert "changelog:" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("source", "latest", "channel", "line"),
    [
        ("0.5.0", "v0.5.0", None, "v0.5.1 [0.5.0 -> 0.5.1]"),
        ("0.5.1", "v0.5.0", None, "v0.5.1 [0.5.0 -> 0.5.1] (uses pre-bumped source version)"),
        ("0.5.0", None, None, "v0.5.0 [none -> 0.5.0] (initial release)"),
        ("0.5.0", "v0.5.0", "rc", "v0.5.1-rc.1 [0.5.0 -> 0.5.1-rc.1] (prerelease bump)"),
        ("0.5.0", None, "rc", "v0.5.0-rc.1 [none -> 0.5.0-rc.1] (initial prerelease)"),
        (
            "0.5.1",
            "v0.5.0",
            "rc",
            "v0.5.1-rc.1 [0.5.0 -> 0.5.1-rc.1] (uses pre-bumped source base)",
        ),
    ],
)
def test_the_plan_says_where_a_version_comes_from(
    workspace, monkeypatch, capsys, source, latest, channel, line
):
    monkeypatch.setattr(orchestrator, "latest_tag_for_unit", lambda _: latest)
    (workspace / "xian-cli/pyproject.toml").write_text(f'version = "{source}"\n')
    (workspace / "xian-cli/CHANGELOG.md").write_text(entries("Fixed"))
    orchestrator.print_plan([plan("xian-cli", channel)])
    assert f"1. xian-cli: {line}" in capsys.readouterr().out.splitlines()


def test_a_package_folder_holds_its_own_changelog(tmp_path):
    folder = tmp_path / "packages/xian-vm-core"
    folder.mkdir(parents=True)
    (folder / "CHANGELOG.md").write_text(entries("Added"))
    unit = orchestrator.UNITS["xian-vm-core"]
    assert orchestrator.release_changelog.level(unit, tmp_path, "0.3.3") == "minor"


@pytest.mark.parametrize(
    ("text", "note"),
    [
        (entries("Added"), "next version: 0.6.0"),
        (entries().replace("0.5.0", "0.7.0"), "next version: 0.7.0"),
        (entries(), "changelog: CHANGELOG.md: nothing under Unreleased"),
    ],
)
def test_the_plan_names_the_next_version_of_an_app(workspace, text, note):
    app = workspace / "xian-bridge"
    app.mkdir()
    (app / "CHANGELOG.md").write_text(text)
    assert orchestrator.change_notes(orchestrator.APPS["xian-bridge"]) == [
        "1 file(s) changed since v0.5.0",
        note,
    ]


def test_the_first_release_of_an_app_has_no_version_to_raise(workspace, monkeypatch):
    monkeypatch.setattr(orchestrator, "latest_tag_for_unit", lambda _: None)
    (workspace / "xian-bridge").mkdir()
    assert "initial release" in orchestrator.change_notes(orchestrator.APPS["xian-bridge"])[1]


@pytest.mark.parametrize("key", sorted({*orchestrator.UNITS, *orchestrator.APPS}))
def test_a_changelog_entry_alone_does_not_plan_a_release(monkeypatch, key):
    unit = {**orchestrator.UNITS, **orchestrator.APPS}[key]
    path = str(orchestrator.release_changelog.path(unit, Path()))
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: [path])
    assert orchestrator.relevant_changed_files(unit, "v1") == []
