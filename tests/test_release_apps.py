"""Package ranges and the independently released apps in the release plan."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

import release_apps as apps
import release_inputs as inputs
import release_orchestrator as orchestrator


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Two Git checkouts: a released SDK and an app that consumes it."""
    monkeypatch.setattr(orchestrator, "WORKSPACE_ROOT", tmp_path)
    # Tests never read the real sibling checkouts. CI has them without branch history.
    repos = {name: orchestrator.RepoConfig(name, tmp_path / name) for name in orchestrator.REPOS}
    monkeypatch.setattr(orchestrator, "REPOS", repos)

    def checkout(name, project, tag, dependencies="[]"):
        repo = orchestrator.RepoConfig(name, tmp_path / name)
        repo.path.mkdir()

        def git(*args):
            return orchestrator.run_git(repo, *args)

        git("init", "-q", "-b", "main")
        for key, value in (
            ("user.name", "Release Tests"),
            ("user.email", "release@example.com"),
            ("commit.gpgsign", "false"),
            ("tag.gpgsign", "false"),
        ):
            git("config", key, value)
        (repo.path / "pyproject.toml").write_text(
            f'[project]\nname = "{project}"\nversion = "{tag[1:]}"\ndependencies = {dependencies}\n'
        )
        git("add", ".")
        git("commit", "-qm", "Release")
        git("tag", tag)
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        return git

    checkout("xian-py", "xian-tech-py", "v0.8.0")
    app = checkout("xian-bridge", "xian-bridge", "v0.1.2", '["xian-tech-py[hybrid]>=0.7.1,<0.8"]')
    return tmp_path, app


@pytest.mark.parametrize(
    ("before", "version", "after"),
    [
        ("xian-tech-py[hybrid]>=0.7.1,<0.8", "0.8.0", "xian-tech-py[hybrid]>=0.8.0,<0.9"),
        ("xian-tech-py>=0.7.1,<1", "0.8.0", "xian-tech-py>=0.8.0,<1"),
        ("xian-tech-py>=1.3.1,<2", "2.0.0", "xian-tech-py>=2.0.0,<3"),
        ("xian-tech-py>=1.3.1,<2.0.0", "2.0.0", "xian-tech-py>=2.0.0,<3"),
        ("xian-tech-py>=0.8.0,<0.9", "0.10.0", "xian-tech-py>=0.10.0,<0.11"),
        ("xian-tech-py>=0.8.0,<0.9", "0.9.0b1", "xian-tech-py>=0.9.0b1,<0.10"),
        ("xian-tech-py[eth,hd]==0.7.1", "0.8.0", "xian-tech-py[eth,hd]==0.8.0"),
    ],
)
def test_a_release_moves_both_limits(tmp_path, before, version, after):
    metadata = tmp_path / "pyproject.toml"
    metadata.write_text(f'dependencies = ["{before}", "requests>=2,<3"]\n')
    assert inputs.requirements(tmp_path, {"xian-tech-py": version}) == {metadata}
    assert metadata.read_text() == f'dependencies = ["{after}", "requests>=2,<3"]\n'
    assert inputs.requirements(tmp_path, {"xian-tech-py": version}) == set()


def test_every_group_and_nested_package_moves(tmp_path):
    nested = tmp_path / "packages/xian-vm-core/pyproject.toml"
    nested.parent.mkdir(parents=True)
    root = tmp_path / "pyproject.toml"
    old = '"xian-tech-accounts>=0.2.2,<0.3"'
    root.write_text(f"[{old}, {old.replace('accounts', 'accounts[hybrid]')}]")
    nested.write_text(f"[{old}]")
    assert inputs.requirements(tmp_path, {"xian-tech-accounts": "0.2.3"}) == {root, nested}
    assert "0.2.2" not in root.read_text() + nested.read_text()


def test_an_unknown_range_form_is_refused_and_a_git_pin_is_kept(tmp_path):
    metadata = tmp_path / "pyproject.toml"
    pinned = '["xian-tech-py @ git+https://example.invalid/x@' + "a" * 40 + '"]'
    metadata.write_text(pinned)
    assert inputs.requirements(tmp_path, {"xian-tech-py": "0.8.0"}) == set()
    metadata.write_text('["xian-tech-py~=0.7"]')
    with pytest.raises(ValueError, match="xian-tech-py~=0.7"):
        inputs.requirements(tmp_path, {"xian-tech-py": "0.8.0"})


@pytest.mark.parametrize("key", ["xian-py", "xian-cli", "xian-abci", "xian-linter"])
def test_files_that_never_ship_do_not_release_a_python_package(monkeypatch, key):
    changed = [
        ".github/workflows/validate.yml",
        "AGENTS.md",
        "README.md",
        "docs/guide.md",
        "release-manifest.json",
        "src/a.py",
        "tests/test_a.py",
        "uv.lock",
    ]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)
    assert orchestrator.relevant_changed_files(orchestrator.UNITS[key], "v1") == ["src/a.py"]


@pytest.mark.parametrize("key", sorted({*orchestrator.UNITS, *orchestrator.APPS}))
def test_a_readme_in_any_folder_can_wait_for_a_release(monkeypatch, key):
    unit = {**orchestrator.UNITS, **orchestrator.APPS}[key]
    folder = unit.include_prefixes[0] if unit.include_prefixes else ""
    changed = [f"{folder}README.md", f"{folder}src/a/README.md"]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)
    assert orchestrator.relevant_changed_files(unit, "v1") == []


def test_shared_packages_ignore_their_own_locks_and_tests(monkeypatch):
    accounts = "packages/xian-accounts"
    changed = [
        f"{accounts}/src/a.py",
        f"{accounts}/tests/test_a.py",
        f"{accounts}/uv.lock",
        "packages/xian-numeric/README.md",
        "packages/xian-vm-core/Cargo.lock",
        "packages/xian-vm-core/tests/vectors/a.json",
        "uv.lock",
    ]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)

    def relevant(key):
        return orchestrator.relevant_changed_files(orchestrator.UNITS[key], "v1")

    assert relevant("xian-accounts") == [f"{accounts}/src/a.py"]
    assert relevant("xian-vm-core") == ["packages/xian-vm-core/Cargo.lock"]
    assert relevant("xian-compiler-core") == relevant("xian-contracting") == []


def test_a_node_lock_change_still_releases_the_stack(monkeypatch):
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: ["uv.lock"])
    assert orchestrator.relevant_changed_files(orchestrator.UNITS["xian-stack"], "v1")


def test_plan_shows_an_app_that_needs_a_release_and_what_it_waits_for(workspace, capsys):
    _, git = workspace
    root = Path(git("rev-parse", "--show-toplevel"))
    (root / "app.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-qm", "Change")
    git("update-ref", "refs/remotes/origin/main", "HEAD")

    orchestrator.print_apps([], published=lambda *_: False)
    text = capsys.readouterr().out
    assert "xian-bridge: 1 file(s) changed since v0.1.2" in text
    assert "raise: xian-tech-py[hybrid]>=0.7.1,<0.8 -> xian-tech-py[hybrid]>=0.8.0,<0.9" in text
    assert "wait for: xian-tech-py 0.8.0" in text

    orchestrator.print_apps([], published=lambda *_: True)
    assert "wait for" not in capsys.readouterr().out


def test_plan_is_silent_about_an_app_that_is_up_to_date(workspace, capsys):
    root, git = workspace
    path = root / "xian-bridge/pyproject.toml"
    path.write_text(path.read_text().replace(">=0.7.1,<0.8", ">=0.8.0,<0.9"))
    git("commit", "-qam", "Raise")
    git("tag", "v0.1.3")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    orchestrator.print_apps([], published=lambda *_: False)
    assert capsys.readouterr().out == ""


def test_an_app_waits_for_the_stack_that_pins_it(workspace, capsys):
    root, _ = workspace
    (root / "xian-bridge").rename(root / "xian-dex-automation")
    stack = orchestrator.ReleasePlan(
        orchestrator.UNITS["xian-stack"], None, None, None, "0.5.0", "bump", [], ""
    )
    orchestrator.print_apps([stack], published=lambda *_: True)
    assert "wait for: xian-stack 0.5.0" in capsys.readouterr().out


def test_align_edits_ranges_and_refreshes_locks_without_committing(workspace, monkeypatch):
    root, git = workspace
    app = root / "xian-bridge"
    (app / "uv.lock").write_text("")
    (app / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {"@xian-tech/client": "file:../xian-js/packages/client"},
                "devDependencies": {"@xian-tech/types": "0.5.1", "astro": "7.5.2"},
            }
        )
    )
    git("add", ".")
    git("commit", "-qm", "Add a web client")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    commands = []
    real = orchestrator.run

    def record(args, *, cwd, capture=True):
        if args[0] == "git":
            return real(args, cwd=cwd, capture=capture)
        commands.append((cwd.name, *args))
        return ""

    monkeypatch.setattr(orchestrator, "run", record)
    versions = {"xian-tech-py": "0.8.0", "@xian-tech/types": "0.6.0", "@xian-tech/client": "0.6.0"}
    head = git("rev-parse", "HEAD")
    orchestrator.align_app("xian-bridge", versions)

    assert "xian-tech-py[hybrid]>=0.8.0,<0.9" in (app / "pyproject.toml").read_text()
    uv, npm = commands
    assert uv[:3] == ("xian-bridge", "uv", "lock")
    assert [arg for arg in uv if arg.startswith("--refresh")] == ["--refresh-package=xian-tech-py"]
    assert npm[:3] == ("xian-bridge", "npm", "install")
    assert "@xian-tech/types@0.6.0" in npm
    assert not any("client" in part for part in npm)
    assert git("rev-parse", "HEAD") == head
    with pytest.raises(orchestrator.ReleaseError, match="dirty"):
        orchestrator.align_app("xian-bridge", versions)


def test_registry_lookup_reports_only_a_missing_version_as_unpublished(monkeypatch):
    seen = []

    def urlopen(url, timeout):
        seen.append(url)
        if "missing" in url:
            raise apps.HTTPError(url, 404, "missing", None, None)
        if "broken" in url:
            raise apps.HTTPError(url, 503, "down", None, None)
        return __import__("io").BytesIO(b"{}")

    monkeypatch.setattr(apps, "urlopen", urlopen)
    assert apps.published("xian-tech-py", "0.8.0")
    assert apps.published("@xian-tech/types", "0.6.0")
    assert seen == [
        "https://pypi.org/pypi/xian-tech-py/0.8.0/json",
        "https://registry.npmjs.org/@xian-tech/types/0.6.0",
    ]
    assert not apps.published("xian-tech-missing", "1.0.0")
    with pytest.raises(apps.HTTPError):
        apps.published("xian-tech-broken", "1.0.0")


def test_intentkit_and_migration_are_never_touched():
    repos = {unit.repo for unit in orchestrator.APPS.values()} | set(orchestrator.CONSUMERS)
    assert not repos & {"xian-intentkit", "xian-migration"}


def test_prepare_raises_a_range_that_an_earlier_release_left_behind(workspace):
    root, _ = workspace
    consumer = root / "xian-contracting"
    consumer.mkdir()
    metadata = consumer / "pyproject.toml"
    metadata.write_text('["xian-tech-py[hybrid]>=0.7.1,<0.8"]')
    assert orchestrator._sync_repo(consumer, {}, {}) == {metadata}
    assert "xian-tech-py[hybrid]>=0.8.0,<0.9" in metadata.read_text()


def test_browser_vm_waits_for_the_native_vm_and_not_for_its_neighbours(monkeypatch, tmp_path):
    repo = orchestrator.RepoConfig("xian-contracting", tmp_path)
    monkeypatch.setitem(orchestrator.REPOS, "xian-contracting", repo)
    (tmp_path / "pyproject.toml").write_text('["xian-tech-vm-core>=0.3.2,<0.4"]')
    monkeypatch.setattr(orchestrator, "latest_tag_for_unit", lambda _: "vm-wasm-v0.3.2")
    changed = ["packages/xian-vm-core/src/lib.rs"]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)
    vm = orchestrator.ReleasePlan(
        orchestrator.UNITS["xian-vm-core"], None, None, None, "0.3.3", "bump", [], ""
    )
    notes = orchestrator.app_notes(
        "xian-vm-wasm", [vm], {"xian-tech-vm-core": "0.3.3"}, lambda *_: False
    )
    assert notes == [
        "1 file(s) changed since vm-wasm-v0.3.2",
        "changelog: packages/xian-vm-core/CHANGELOG.md: nothing under Unreleased",
        "wait for: xian-vm-core 0.3.3",
    ]


def test_a_package_inside_an_app_repository_is_planned_by_its_own_files(monkeypatch, tmp_path):
    monkeypatch.setattr(orchestrator, "WORKSPACE_ROOT", tmp_path)
    (tmp_path / "xian-nft").mkdir()
    (tmp_path / "xian-nft/pyproject.toml").write_text('["xian-tech-py>=0.7.1,<0.8"]')
    monkeypatch.setattr(orchestrator, "latest_tag_for_unit", lambda _: "client-v0.1.0")
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)

    def notes(name):
        return orchestrator.app_notes(name, [], {"xian-tech-py": "0.8.0"}, lambda *_: True)

    changed = ["src/site.ts", "client/tests/test_mint.py"]
    assert notes("xian-nft-client") == []
    changed = ["client/src/mint.py"]
    assert notes("xian-nft-client") == [
        "1 file(s) changed since client-v0.1.0",
        "changelog: client/CHANGELOG.md: nothing under Unreleased",
    ]
    # The repository's own entry reports its version ranges.
    assert notes("xian-nft") == ["raise: xian-tech-py>=0.7.1,<0.8 -> xian-tech-py>=0.8.0,<0.9"]


def test_align_includes_the_nft_client_when_only_it_needs_the_new_sdk(tmp_path):
    root = tmp_path / "xian-nft"
    client = root / "client/pyproject.toml"
    client.parent.mkdir(parents=True)
    latest = 'dependencies = ["xian-tech-py[hybrid]>=0.10.0,<0.11"]'
    (root / "pyproject.toml").write_text(latest)
    client.write_text('dependencies = ["xian-tech-py[hybrid]>=0.9.0,<0.10"]')
    versions = {"xian-tech-py": "0.10.0"}

    assert orchestrator.package_notes(root, versions) == [
        "raise: xian-tech-py[hybrid]>=0.9.0,<0.10 -> xian-tech-py[hybrid]>=0.10.0,<0.11"
    ]
    assert inputs.requirements(root, versions) == {client}
    assert client.read_text() == latest
    assert inputs.requirements(root, versions) == set()


def test_align_ignores_a_client_directory_belonging_to_another_project(tmp_path):
    client = tmp_path / "client/pyproject.toml"
    client.parent.mkdir()
    client.write_text('dependencies = ["xian-tech-py>=0.9.0,<0.10"]')
    assert inputs.requirements(tmp_path, {"xian-tech-py": "0.10.0"}) == set()


def test_align_stops_before_editing_when_a_package_is_not_live(workspace):
    root, git = workspace
    metadata = root / "xian-bridge/pyproject.toml"
    before = metadata.read_text()
    with pytest.raises(orchestrator.ReleaseError, match="xian-tech-py 0.8.0"):
        orchestrator.align_apps(["xian-bridge"], published=lambda *_: False)
    assert metadata.read_text() == before

    orchestrator.align_apps([], published=lambda *_: True)
    assert ">=0.8.0,<0.9" in metadata.read_text()
    assert git("status", "--porcelain")


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (["plan"], ["plan", "apps"]),
        (["plan", "--no-fetch"], ["plan"]),
        (["align", "xian-bridge"], [["xian-bridge"]]),
    ],
)
def test_commands_reach_the_app_functions(workspace, monkeypatch, command, expected):
    calls = []
    fetched = []
    monkeypatch.setattr(sys, "argv", ["release_orchestrator.py", *command])
    monkeypatch.setattr(orchestrator, "collect_repo_states", lambda fetch: {})
    monkeypatch.setattr(orchestrator, "plan_releases", lambda *_, **__: [])
    monkeypatch.setattr(orchestrator, "fetch_repo", lambda repo: fetched.append(repo.name))
    monkeypatch.setattr(orchestrator, "print_plan", lambda _: calls.append("plan"))
    monkeypatch.setattr(orchestrator, "print_apps", lambda _: calls.append("apps"))
    monkeypatch.setattr(orchestrator, "align_apps", calls.append)
    orchestrator.main()
    assert calls == expected
    assert fetched == ([] if "--no-fetch" in command else ["xian-bridge"])


def test_align_leaves_an_up_to_date_app_alone(workspace, monkeypatch, capsys):
    root, git = workspace
    app = root / "xian-bridge"
    path = app / "pyproject.toml"
    path.write_text(path.read_text().replace(">=0.7.1,<0.8", ">=0.8.0,<0.9"))
    (app / "package.json").write_text('{"dependencies": {"@xian-tech/types": "0.6.0"}}')
    git("add", ".")
    git("commit", "-qm", "Raise")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    commands = []
    real = orchestrator.run

    def record(args, *, cwd, capture=True):
        if args[0] != "git":
            commands.append(args)
            return ""
        return real(args, cwd=cwd, capture=capture)

    monkeypatch.setattr(orchestrator, "run", record)
    orchestrator.align_app("xian-bridge", {"xian-tech-py": "0.8.0", "@xian-tech/types": "0.6.0"})
    assert commands == []
    assert capsys.readouterr().out == ""


def test_align_reports_what_it_changed(workspace, capsys):
    orchestrator.align_app("xian-bridge", {"xian-tech-py": "0.8.0"})
    assert capsys.readouterr().out == "xian-bridge: updated. Run its tests, then commit.\n"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"branch": "fix"}, "branch is fix"),
        ({"clean": False}, "working tree is dirty"),
        ({"ahead": 1}, "ahead/behind is 1/0"),
        ({"behind": 1}, "ahead/behind is 0/1"),
        ({"origin_sha": "b" * 40}, "ahead/behind is 0/0"),
    ],
)
def test_only_a_clean_synchronized_main_is_edited(change, message):
    state = {
        "branch": "main",
        "clean": True,
        "head_sha": "a" * 40,
        "origin_sha": "a" * 40,
        "ahead": 0,
        "behind": 0,
    }
    orchestrator.ensure_repo_ready("xian-dex", orchestrator.RepoState(**state))
    with pytest.raises(orchestrator.ReleaseError, match=message):
        orchestrator.ensure_repo_ready("xian-dex", orchestrator.RepoState(**{**state, **change}))


def test_release_tooling_does_not_release_the_stack_itself(monkeypatch):
    changed = [
        "docs/RELEASES.md",
        "scripts/release_apps.py",
        "scripts/release_catalog.py",
        "scripts/release_changelog.py",
        "scripts/release_inputs.py",
        "scripts/release_manifest.py",
        "scripts/release_orchestrator.py",
        "scripts/release_publish.py",
        "scripts/trusted_publishers.py",
        "tests/test_release_apps.py",
    ]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)
    # The image build reads release_manifest.py.
    selected = orchestrator.relevant_changed_files(orchestrator.UNITS["xian-stack"], "v1")
    assert selected == ["scripts/release_manifest.py"]
