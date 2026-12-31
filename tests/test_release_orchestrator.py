from __future__ import annotations

import json
import sys
import tomllib
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

import release_orchestrator as orchestrator
import trusted_publishers
from release_manifest import malachite_candidate


def test_sdk_follows_contracting_only_with_matching_npm_compiler(tmp_path):
    sdk = tmp_path / "xian-js"
    sdk.mkdir()
    name = "@xian-tech/compiler"
    path = "packages/xian-compiler-core/npm/package.json"
    compiler = tmp_path / "xian-contracting" / path
    compiler.parent.mkdir(parents=True)
    compiler.write_text(json.dumps({"name": name, "version": "0.4.0"}))
    spec = {"path": path, "version": "0.3.1"}
    prior = {"ref": "a" * 40, "packages": {name: spec}}
    manifest = sdk / "release-manifest.json"
    manifest.write_text(json.dumps({"components": {"xian-contracting": prior}}))
    refs = {"xian-contracting": "b" * 40}
    lock = sdk / "package-lock.json"
    lock.write_text(json.dumps({"packages": {"node_modules/" + name: {"version": "0.3.1"}}}))
    assert orchestrator._sync_repo(sdk, refs, {}) == set()
    assert json.loads(manifest.read_text())["components"]["xian-contracting"] == prior

    lock.write_text(json.dumps({"packages": {"node_modules/" + name: {"version": "0.4.0"}}}))
    assert orchestrator._sync_repo(sdk, refs, {}) == {manifest}
    updated = json.loads(manifest.read_text())["components"]["xian-contracting"]
    assert updated["ref"] == refs["xian-contracting"]
    assert updated["packages"][name]["version"] == "0.4.0"
    assert orchestrator._sync_repo(sdk, refs, {}) == set()


def test_trusted_publishers_cover_every_python_package():
    publishers = {publisher.project: publisher for publisher in trusted_publishers.PUBLISHERS}
    assert len(publishers) == 11
    assert publishers["xian-tech-vm-core"].environment == "pypi-xian-vm-core"
    client = publishers["xian-tech-nft"]
    assert (client.repository, client.workflow) == ("xian-nft", "release-client.yml")
    assert publishers["xian-tech-wallet-cli"].environment == "pypi"
    docs = Path(__file__).absolute().parents[1] / "docs/RELEASES.md"
    assert trusted_publishers.render_markdown().strip() in docs.read_text()


@pytest.mark.parametrize(
    ("unit", "latest", "source", "level", "expected"),
    [
        ("xian-linter", "0.5.0-rc.2", "0.5.0-rc.2", "patch", "0.5.0"),
        ("xian-linter", "0.5.0", "0.5.1-rc.2", "patch", "0.5.1"),
        ("xian-linter", None, "0.5.0-rc.2", "patch", "0.5.0"),
        ("xian-linter", "0.5.0-rc.2", "0.5.0-rc.2", "minor", "0.5.0"),
        ("xian-linter", "0.5.1-rc.2", "0.5.1-rc.2", "patch", "0.5.1"),
        ("xian-linter", "0.5.1-rc.2", "0.5.1-rc.2", "minor", "0.6.0"),
        ("xian-linter", "0.5.0-rc.2", "0.5.0-rc.2", "major", "1.0.0"),
        ("xian-linter", "1.0.0-rc.2", "1.0.0-rc.2", "major", "1.0.0"),
        ("xian-linter", "1.0.1-rc.2", "1.0.1-rc.2", "major", "2.0.0"),
        ("xian-linter", "1.4.2", "1.4.2", "major", "2.0.0"),
        ("xian-linter", "0.5.0", "0.5.0", None, "0.5.1"),
        ("xian-linter", "0.5.0", "0.6.0", None, "0.6.0"),
        ("xian-stack", "0.5.0-rc.2", None, "patch", "0.5.0"),
        ("xian-stack", "0.5.0", None, "patch", "0.5.1"),
    ],
)
def test_default_release_plan_targets_stable_versions(unit, latest, source, level, expected):
    target, _ = orchestrator.choose_target_version(orchestrator.UNITS[unit], latest, source, level)
    assert target == expected


@pytest.mark.parametrize(
    ("level", "channel", "expected"),
    [
        ("patch", "rc", "0.5.0-rc.3"),
        ("minor", "rc", "0.5.0-rc.3"),
        ("major", "rc", "1.0.0-rc.1"),
        (None, "beta", "0.5.0-beta.1"),
    ],
)
@pytest.mark.parametrize("source", [None, "0.5.0-rc.2"])
def test_a_prerelease_continues_its_series_until_the_version_changes(
    source, level, channel, expected
):
    unit = orchestrator.UNITS["xian-stack" if source is None else "xian-linter"]
    target, mode = orchestrator.choose_target_version(unit, "0.5.0-rc.2", source, level, channel)
    assert (target, mode) == (expected, f"{channel}-bump")


@pytest.mark.parametrize("unit_key", ["xian-linter", "xian-stack"])
@pytest.mark.parametrize(
    ("latest", "channel", "expected"),
    [
        ("0.5.0-rc.2", None, ["v0.5.0"]),
        ("0.5.0-rc.2", "rc", []),
        ("0.5.0", None, []),
    ],
)
def test_stable_release_plan_promotes_an_unchanged_candidate(
    monkeypatch, unit_key, latest, channel, expected
):
    monkeypatch.setattr(
        orchestrator, "latest_tag_for_unit", lambda unit: f"{unit.tag_prefix}{latest}"
    )
    monkeypatch.setattr(orchestrator, "relevant_changed_files", lambda *_: [])
    monkeypatch.setattr(orchestrator, "build_stack_manifest_updates", lambda _: {})
    monkeypatch.setattr(orchestrator, "read_source_version", lambda _: latest)
    monkeypatch.setattr(orchestrator.release_changelog, "read", lambda *_: "## Unreleased\n")
    monkeypatch.setattr(orchestrator, "tag_exists", lambda *_: False)

    plans = orchestrator.plan_releases(
        {},
        prerelease_channel=channel,
        skip_units=set(orchestrator.UNITS) - {unit_key},
    )

    assert [plan.tag for plan in plans] == expected
    assert all("promote" in plan.reason for plan in plans)


@pytest.mark.parametrize("unit_key", ["xian-compiler-core", "xian-vm-core"])
def test_contract_abi_changes_release_its_consumers(monkeypatch, unit_key):
    changed = ["packages/xian-contract-abi/src/lib.rs"]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)
    assert orchestrator.relevant_changed_files(orchestrator.UNITS[unit_key], None) == changed


@pytest.mark.parametrize(
    "dependency",
    [
        "xian-matrict/native/wallet.c",
        "xian-fastpath-core/src/lib.rs",
        "xian-compiler-core/src/lib.rs",
    ],
)
def test_native_dependencies_version_with_the_vm(monkeypatch, dependency):
    changed = [f"packages/{dependency}"]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: changed)
    assert orchestrator.relevant_changed_files(orchestrator.UNITS["xian-vm-core"], None) == changed
    assert "xian-zk" not in orchestrator.UNITS


def test_wallet_lock_tracks_types_in_each_linked_sdk_package(tmp_path, monkeypatch):
    wallet = orchestrator.UNITS["xian-wallet-browser"]
    monkeypatch.setitem(
        orchestrator.REPOS, wallet.repo, orchestrator.RepoConfig(wallet.repo, tmp_path)
    )
    for name in (
        "package.json",
        "packages/wallet-core/package.json",
        "apps/wallet-extension/package.json",
        "apps/wallet-extension/public/manifest.json",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"version":"0.4.0"}')
    packages = {
        f"../xian-js/packages/{name}": {
            "version": "0.5.0",
            "dependencies": {"@xian-tech/types": "0.5.0"},
        }
        for name in ("client", "dex", "provider")
    }
    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": packages}))
    sdk = release_plan()
    sdk.target_version = "0.5.1"
    plan = orchestrator.ReleasePlan(wallet, None, None, "0.4.0", "0.4.1", "bump", [], "")

    orchestrator.sync_unit_files(plan, {"xian-js": sdk})
    for package in json.loads(lock.read_text())["packages"].values():
        assert package["version"] == package["dependencies"]["@xian-tech/types"] == "0.5.1"
    assert orchestrator.sync_unit_files(plan, {"xian-js": sdk}) == []


@pytest.fixture
def release_repo(tmp_path, monkeypatch):
    repo = orchestrator.RepoConfig("xian-stack", tmp_path)
    monkeypatch.setitem(orchestrator.REPOS, repo.name, repo)

    def git(*args):
        return orchestrator.run_git(repo, *args)

    git("init", "--quiet")
    git("config", "user.name", "Release Tests")
    git("config", "user.email", "release@example.com")
    git("config", "commit.gpgsign", "false")
    git("config", "tag.gpgsign", "false")
    git("config", "diff.renames", "true")
    (tmp_path / "app.py").write_text("VERSION = 1\n")
    (tmp_path / "runtime settings.toml").write_text("enabled = true\n")
    git("add", "app.py", "runtime settings.toml")
    git("commit", "-qm", "Initial release")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    return git


def test_release_planning_includes_the_source_of_a_move_to_excluded_docs(tmp_path, release_repo):
    git = release_repo
    unit = orchestrator.UNITS["xian-stack"]
    git("tag", "v1.0.0")
    (tmp_path / "docs").mkdir()
    git("mv", "app.py", "docs/example.py")
    git("commit", "-qm", "Move an application file into the docs")
    git("update-ref", "refs/remotes/origin/main", "HEAD")

    assert orchestrator.relevant_changed_files(unit, "v1.0.0") == ["app.py"]


def test_native_release_advances_executable_source_and_lock_together(
    tmp_path, release_repo, monkeypatch
):
    repo_root = Path(__file__).resolve().parents[1]
    candidate = malachite_candidate(
        json.loads((repo_root / "release-manifest.json").read_text()),
        "a" * 40,
        "0.1.0",
        "b" * 64,
        "native",
    )
    recipe = tmp_path / "release-manifest.json"
    recipe.write_text(json.dumps(candidate))
    revised_ref = "c" * 40

    def resolve(repo, *_args):
        return (
            revised_ref if repo.name == "xian-abci" else candidate["components"][repo.name]["ref"]
        )

    def read_new_lock(repo_path, ref):
        assert repo_path == orchestrator.REPOS["xian-abci"].path
        assert ref == revised_ref
        return "0.1.1", "d" * 64

    monkeypatch.setattr(orchestrator, "run_git", resolve)
    monkeypatch.setattr(orchestrator, "malachite_source_inputs", read_new_lock)
    unit = orchestrator.UNITS["xian-stack"]
    plan = orchestrator.ReleasePlan(unit, "v1.0.0", "1.0.0", None, "1.0.1", "patch", [], "")

    assert orchestrator.sync_unit_files(plan, {}) == [recipe]
    revised = json.loads(recipe.read_text())
    assert revised["components"]["xian-abci"]["ref"] == revised_ref
    assert revised["build"]["malachite_version"] == "0.1.1"
    assert revised["build"]["malachite_cargo_lock_sha256"] == "d" * 64


def test_native_release_locks_the_vm_version_at_the_selected_commit(
    tmp_path, release_repo, monkeypatch
):
    root = Path(__file__).resolve().parents[1]
    recipe = tmp_path / "release-manifest.json"
    recipe.write_bytes((root / "release-manifest.json").read_bytes())
    ref = "b" * 40
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "xian-tech-vm-core"\nversion = "0.3.0"\n'
        'source = { directory = "../xian-contracting/packages/xian-vm-core" }\n'
        '[[package]]\nname = "xian-stack"\nversion = "0.0.0"\nsource = { editable = "." }\n'
        '[[package]]\nname = "xian-tech-abci"\nsource = { editable = "../xian-abci" }\n'
        '[[package]]\nname = "requests"\nversion = "2.0.0"\nsource = { registry = "pypi" }\n'
    )
    monkeypatch.setattr(
        orchestrator, "build_stack_manifest_updates", lambda _: {"xian-contracting": ref}
    )

    def show(repo, *args):
        assert repo == orchestrator.REPOS["xian-contracting"]
        assert args == ("show", f"{ref}:packages/xian-vm-core/pyproject.toml")
        return '[project]\nname = "xian-tech-vm-core"\nversion = "0.3.2"\n'

    monkeypatch.setattr(orchestrator, "run_git", show)
    unit = orchestrator.UNITS["xian-stack"]
    plan = orchestrator.ReleasePlan(unit, "v1.0.0", "1.0.0", None, "1.0.1", "patch", [], "")

    assert set(orchestrator.sync_unit_files(plan, {})) == {recipe, lock}
    assert tomllib.loads(lock.read_text())["package"][0]["version"] == "0.3.2"


@pytest.mark.parametrize("key", ["xian-vm-core", "xian-runtime-types", "xian-cli", "xian-py"])
def test_release_keeps_own_python_package_versions_in_sync(tmp_path, monkeypatch, key):
    unit = orchestrator.UNITS[key]
    repo = orchestrator.RepoConfig(unit.repo, tmp_path)
    monkeypatch.setitem(orchestrator.REPOS, unit.repo, repo)
    subproject = unit.repo == "xian-contracting"
    project = tmp_path / "packages" / key if subproject else tmp_path
    project.mkdir(parents=True, exist_ok=True)
    metadata = project / "pyproject.toml"
    metadata.write_text(f'[project]\nname = "{unit.display_name}"\nversion = "0.3.0"\n')
    locks = {tmp_path / "uv.lock", project / "uv.lock"}
    unrelated = tmp_path / "packages/other/uv.lock"
    unrelated.parent.mkdir(parents=True)
    original = (
        f'[[package]]\nname = "{unit.display_name}"\nversion = "0.2.0"\n'
        'source = { registry = "pypi" }\n'
        '[[package]]\nname = "other"\nversion = "0.5.0"\nsource = { editable = "." }\n'
    )
    unrelated.write_text(original)
    for path in locks:
        path.write_text(
            f'[[package]]\nname = "{unit.display_name}"\nversion = "0.3.0"\n'
            f'source = {{ editable = "{project.relative_to(path.parent)}" }}\n'
        )
    plan = orchestrator.ReleasePlan(unit, None, None, "0.3.0", "0.3.1-rc.2", "bump", [], "")

    assert set(orchestrator.sync_unit_files(plan, {})) == {metadata, *locks}
    assert unrelated.read_text() == original
    for path in locks:
        assert tomllib.loads(path.read_text())["package"][0]["version"] == "0.3.1rc2"
    assert orchestrator.sync_unit_files(plan, {}) == []


@pytest.mark.parametrize("stable_tag", [None, "v1.0.0"])
def test_release_planning_distinguishes_unpromoted_and_promoted_candidates(
    release_repo, monkeypatch, stable_tag
):
    git = release_repo
    unit = orchestrator.UNITS["xian-stack"]
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00Z")
    if stable_tag is not None:
        git("tag", "-am", "Stable", stable_tag)
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-02T00:00:00Z")
    git("tag", "-am", "Candidate", "v1.0.0-rc.2")

    assert orchestrator.latest_tag_for_unit(unit) == (stable_tag or "v1.0.0-rc.2")


def test_release_planning_follows_the_nearest_tag_across_version_resets(release_repo):
    git = release_repo
    unit = orchestrator.UNITS["xian-stack"]
    git("tag", "v1.0.0")
    git("commit", "--allow-empty", "-qm", "Restart the version series")
    git("tag", "v0.1.0")
    git("update-ref", "refs/remotes/origin/main", "HEAD")

    assert orchestrator.latest_tag_for_unit(unit) == "v0.1.0"


@pytest.mark.parametrize(
    ("version", "reasons"),
    [
        ("0.4.0", ["xian-tech-compiler-core>=0.3.2,<0.4 -> xian-tech-compiler-core>=0.4.0,<0.5"]),
        ("0.3.2", []),
    ],
)
def test_a_published_range_that_has_to_move_plans_a_release(
    tmp_path, release_repo, monkeypatch, version, reasons
):
    project = tmp_path / "pyproject.toml"
    project.write_text('compile = ["xian-tech-compiler-core>=0.3.2,<0.4"]\n')
    release_repo("add", "pyproject.toml")
    release_repo("commit", "-qm", "Add the package")
    release_repo("tag", "v0.8.2")
    release_repo("update-ref", "refs/remotes/origin/main", "HEAD")
    # The range moved here, but users still have the published one.
    project.write_text('compile = ["xian-tech-compiler-core>=0.4.0,<0.5"]\n')
    monkeypatch.setattr(orchestrator, "read_source_version", lambda _: "0.8.2")
    monkeypatch.setitem(orchestrator.REPOS, "xian-py", orchestrator.RepoConfig("xian-py", tmp_path))
    compiler = orchestrator.UNITS["xian-compiler-core"]
    provider = orchestrator.ReleasePlan(compiler, None, None, None, version, "bump", [], "")

    plan = orchestrator.plan_release_unit(
        orchestrator.UNITS["xian-py"],
        {"xian-compiler-core": provider},
        prerelease_channel=None,
        force_all=False,
    )

    assert ([plan.reason] if plan else []) == reasons


@pytest.mark.parametrize(("key", "tag"), [("xian-py", None), ("xian-linter", "v0.6.0")])
def test_only_released_packages_with_managed_ranges_are_compared(key, tag):
    compiler = orchestrator.UNITS["xian-compiler-core"]
    provider = orchestrator.ReleasePlan(compiler, None, None, None, "0.4.0", "bump", [], "")
    with patch.object(orchestrator, "run_git", side_effect=AssertionError("read a package")):
        assert orchestrator.range_reasons(orchestrator.UNITS[key], tag, {"x": provider}) == []


def test_initial_release_planning_reads_the_origin_main_tree(tmp_path, release_repo):
    git = release_repo
    unit = orchestrator.UNITS["xian-stack"]
    git("rm", "app.py")
    (tmp_path / "local-only.py").write_text("VERSION = 2\n")
    git("add", "local-only.py")

    assert orchestrator.relevant_changed_files(unit, None) == ["app.py", "runtime settings.toml"]


def repo_state(sha: str) -> orchestrator.RepoState:
    return orchestrator.RepoState(
        branch="main",
        clean=True,
        head_sha=sha,
        origin_sha=sha,
        ahead=0,
        behind=0,
    )


def check_run(
    *,
    name: str = "validate",
    status: str = "completed",
    conclusion: str | None = "success",
    url: str = "https://github.com/xian-technology/example/actions/runs/1",
    database_id: int = 1,
) -> orchestrator.GithubCheckRun:
    return orchestrator.GithubCheckRun(
        name=name,
        status=status,
        conclusion=conclusion,
        url=url,
        started_at="2026-07-11T08:00:00Z",
        completed_at="2026-07-11T08:01:00Z",
        database_id=database_id,
    )


def release_plan() -> orchestrator.ReleasePlan:
    return orchestrator.ReleasePlan(
        unit=orchestrator.UNITS["xian-js"],
        latest_tag="v0.2.0",
        latest_version="0.2.0",
        source_version="0.2.1",
        target_version="0.2.1",
        version_mode="prebumped",
        changed_files=["packages/client/src/index.ts"],
        reason="test plan",
    )


class ReleaseOrchestratorGithubCheckTests(unittest.TestCase):
    def test_shared_numeric_changes_select_both_native_distributions(self) -> None:
        files = ["packages/xian-numeric/src/lib.rs", "packages/xian-accounts/README.md"]
        with patch.object(orchestrator, "list_changed_files", return_value=files):
            for key in ("xian-compiler-core", "xian-vm-core"):
                unit = orchestrator.UNITS[key]
                self.assertIn(key, orchestrator.UNITS)
                self.assertEqual(orchestrator.relevant_changed_files(unit, None), files[:1])

    def test_xian_intentkit_is_not_a_coordinated_release_unit(self) -> None:
        self.assertNotIn("xian-intentkit", orchestrator.UNITS)
        self.assertNotIn("xian-intentkit", orchestrator.UNITS)
        self.assertNotIn("xian-intentkit", orchestrator.REPOS)

    def test_ensure_github_checks_green_accepts_completed_green_checks(self) -> None:
        states = {
            "xian-configs": repo_state("a" * 40),
            "xian-js": repo_state("b" * 40),
        }
        checks = {
            "xian-configs": [check_run(name="validate")],
            "xian-js": [
                check_run(name="validate"),
                check_run(name="release", conclusion="skipped"),
            ],
        }

        with patch.object(
            orchestrator,
            "github_check_runs",
            side_effect=lambda repo_name, _sha: checks[repo_name],
        ):
            orchestrator.ensure_github_checks_green(states, [release_plan()])

    def test_ensure_github_checks_green_rejects_failed_checks(self) -> None:
        states = {
            "xian-configs": repo_state("a" * 40),
            "xian-js": repo_state("b" * 40),
        }
        checks = {
            "xian-configs": [check_run(name="validate")],
            "xian-js": [check_run(name="validate", conclusion="failure")],
        }

        with patch.object(
            orchestrator,
            "github_check_runs",
            side_effect=lambda repo_name, _sha: checks[repo_name],
        ):
            with self.assertRaisesRegex(orchestrator.ReleaseError, "xian-js.*validate"):
                orchestrator.ensure_github_checks_green(states, [release_plan()])

    def test_ensure_github_checks_green_rejects_missing_checks(self) -> None:
        states = {
            "xian-configs": repo_state("a" * 40),
            "xian-js": repo_state("b" * 40),
        }
        checks = {
            "xian-configs": [check_run(name="validate")],
            "xian-js": [],
        }

        with patch.object(
            orchestrator,
            "github_check_runs",
            side_effect=lambda repo_name, _sha: checks[repo_name],
        ):
            with self.assertRaisesRegex(orchestrator.ReleaseError, "no GitHub check runs"):
                orchestrator.ensure_github_checks_green(states, [release_plan()])

    def test_ensure_github_checks_green_inspects_checks_on_later_pages(self) -> None:
        states = {
            "xian-configs": repo_state("a" * 40),
            "xian-js": repo_state("b" * 40),
        }
        green = {"name": "validate", "status": "completed", "conclusion": "success"}
        failed = {"name": "late-check", "status": "completed", "conclusion": "failure"}

        def gh(_command, *args):
            if "/actions/runs?" in args[-1]:
                return json.dumps({"workflow_runs": []})
            pages = [{"check_runs": [green]}]
            if any("repos/xian-technology/xian-js/" in argument for argument in args):
                pages.append({"check_runs": [failed]})
            return json.dumps(pages if "--paginate" in args and "--slurp" in args else pages[0])

        with patch.object(orchestrator, "run_gh", side_effect=gh):
            with self.assertRaisesRegex(orchestrator.ReleaseError, "xian-js.*late-check"):
                orchestrator.ensure_github_checks_green(states, [release_plan()])

    def test_a_resumed_release_does_not_wait_for_the_release_runs_it_started(self) -> None:
        """Other units can share the commit of a tag whose release workflow still runs."""
        states = {name: repo_state("a" * 40) for name in ("xian-configs", "xian-js")}
        checks = [
            {"name": name, "status": status, "conclusion": conclusion, "check_suite": {"id": suite}}
            for name, status, conclusion, suite in (
                ("validate", "completed", "success", 1),
                ("build-rust-wheels", "in_progress", None, 2),
            )
        ]

        def verify(branch, status):
            runs = [
                {"check_suite_id": 1, "head_branch": "main", "status": "completed"},
                {"check_suite_id": 2, "head_branch": branch, "status": status},
            ]

            def gh(*args):
                if "/check-runs" in args[-1]:
                    return json.dumps([{"check_runs": checks}])
                return json.dumps({"workflow_runs": runs})

            with patch.object(orchestrator, "run_gh", side_effect=gh):
                orchestrator.ensure_github_checks_green(states, [release_plan()])

        verify("vm-core-v0.4.0", "in_progress")
        # Unfinished work on main still blocks, and so does a release that ended badly.
        with self.assertRaisesRegex(orchestrator.ReleaseError, "build-rust-wheels: in_progress"):
            verify("main", "in_progress")
        checks[1].update(status="completed", conclusion="failure")
        with self.assertRaisesRegex(orchestrator.ReleaseError, "build-rust-wheels.*failure"):
            verify("vm-core-v0.4.0", "completed")

    def test_latest_check_runs_by_name_uses_latest_attempt(self) -> None:
        stale = check_run(conclusion="failure", database_id=1)
        latest = check_run(conclusion="success", database_id=2)

        self.assertEqual(orchestrator.latest_check_runs_by_name([stale, latest]), [latest])

    def test_an_earlier_green_check_cannot_hide_work_still_in_flight(self) -> None:
        states = {name: repo_state("a" * 40) for name in ("xian-configs", "xian-js")}
        green = check_run()
        for status, start in (("queued", ""), ("in_progress", "2026-07-11T08:00:30Z")):
            pending = replace(
                green,
                status=status,
                conclusion=None,
                started_at=start,
                completed_at="",
                database_id=2,
            )
            with (
                self.subTest(status=status),
                patch.object(orchestrator, "github_check_runs", return_value=[green, pending]),
            ):
                with self.assertRaisesRegex(orchestrator.ReleaseError, f"{status}/pending"):
                    orchestrator.ensure_github_checks_green(states, [release_plan()])

    def test_a_slower_success_cannot_erase_a_later_attempts_failure(self) -> None:
        slow = check_run()
        latest = replace(
            slow,
            started_at="2026-07-11T08:00:20Z",
            completed_at="2026-07-11T08:00:40Z",
            database_id=2,
            conclusion="failure",
        )
        for runs in ([slow, latest], [latest, slow]):
            self.assertEqual(orchestrator.latest_check_runs_by_name(runs), [latest])

    def test_xian_js_source_version_ignores_private_example_version(self) -> None:
        with TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "examples/browser-dapp").mkdir(parents=True)
            (repo / "examples/browser-dapp/package.json").write_text(
                json.dumps({"version": "0.2.0"})
            )
            (repo / "package.json").write_text(json.dumps({"version": "0.3.0"}))
            for package_path in orchestrator.XIAN_JS_PUBLISHABLE_PACKAGE_PATHS:
                manifest = repo / package_path / "package.json"
                manifest.parent.mkdir(parents=True, exist_ok=True)
                manifest.write_text(json.dumps({"version": "0.3.0"}))

            with patch.dict(
                orchestrator.REPOS,
                {"xian-js": orchestrator.RepoConfig(name="xian-js", path=repo)},
            ):
                self.assertEqual(
                    orchestrator.read_source_version(orchestrator.UNITS["xian-js"]),
                    "0.3.0",
                )

    def test_xian_js_source_version_includes_dex_package(self) -> None:
        with TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            (repo / "package.json").write_text(json.dumps({"version": "0.3.0"}))
            for package_path in orchestrator.XIAN_JS_PUBLISHABLE_PACKAGE_PATHS:
                manifest = repo / package_path / "package.json"
                manifest.parent.mkdir(parents=True, exist_ok=True)
                package_version = "0.2.0" if package_path == "packages/dex" else "0.3.0"
                manifest.write_text(json.dumps({"version": package_version}))

            with patch.dict(
                orchestrator.REPOS,
                {"xian-js": orchestrator.RepoConfig(name="xian-js", path=repo)},
            ):
                with self.assertRaisesRegex(orchestrator.ReleaseError, "packages/dex"):
                    orchestrator.read_source_version(orchestrator.UNITS["xian-js"])


def test_linter_release_updates_both_package_versions_and_locks(tmp_path: Path) -> None:
    unit = orchestrator.UNITS["xian-linter"]
    plan = orchestrator.ReleasePlan(
        unit=unit,
        latest_tag="v0.4.3",
        latest_version="0.4.3",
        source_version="0.4.4",
        target_version="0.4.5-rc.1",
        version_mode="bump",
        changed_files=[],
        reason="test",
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.4.4"\n')
    (tmp_path / "Cargo.toml").write_text('[package]\nversion = "0.4.4"\n')
    (tmp_path / "Cargo.lock").write_text(
        'version = 4\n\n[[package]]\nname = "xian-linter"\nversion = "0.4.4"\n'
    )
    (tmp_path / "uv.lock").write_text(
        'version = 1\n\n[[package]]\nname = "xian-tech-linter"\nversion = "0.4.4"\n'
    )
    with patch.dict(
        orchestrator.REPOS, {"xian-linter": orchestrator.RepoConfig("xian-linter", tmp_path)}
    ):
        changed = orchestrator.sync_unit_files(plan, {})

    assert {path.name for path in changed} == {
        "pyproject.toml",
        "Cargo.toml",
        "Cargo.lock",
        "uv.lock",
    }
    assert (
        tomllib.loads((tmp_path / "pyproject.toml").read_text())["project"]["version"]
        == "0.4.5-rc.1"
    )
    assert (
        tomllib.loads((tmp_path / "Cargo.toml").read_text())["package"]["version"] == "0.4.5-rc.1"
    )
    assert (
        tomllib.loads((tmp_path / "Cargo.lock").read_text())["package"][0]["version"]
        == "0.4.5-rc.1"
    )
    assert tomllib.loads((tmp_path / "uv.lock").read_text())["package"][0]["version"] == "0.4.5rc1"


if __name__ == "__main__":
    unittest.main()


def test_apply_never_prepares_or_tags_unverified_inputs():
    plans = [release_plan()]
    states = {name: repo_state("a" * 40) for name in ("xian-js", "xian-configs")}
    with (
        patch.object(orchestrator, "ensure_github_checks_green"),
        patch.object(orchestrator, "ensure_changelogs"),
        patch.object(
            orchestrator, "_sync_repo", side_effect=lambda root, *_: {root / "unprepared"}
        ),
        patch.object(orchestrator, "run_git", return_value="") as git,
        pytest.raises(orchestrator.ReleaseError, match="unprepared"),
    ):
        orchestrator.apply_plan(plans, states)
    assert not any(c.args[1] in ("commit", "tag", "push") for c in git.call_args_list)


def test_skipped_checks_alone_do_not_qualify_a_release():
    states = {name: repo_state("a" * 40) for name in ("xian-js", "xian-configs")}
    with (
        patch.object(
            orchestrator,
            "github_check_runs",
            return_value=[check_run(name="validate", conclusion="skipped")],
        ),
        pytest.raises(orchestrator.ReleaseError, match="successful"),
    ):
        orchestrator.ensure_github_checks_green(states, [release_plan()])


def test_lexer_patch_selects_vm(monkeypatch):
    change = ["packages/xian-compiler-core/patches/unic-ucd-ident/src/lib.rs"]
    monkeypatch.setattr(orchestrator, "list_changed_files", lambda *_: change)
    assert orchestrator.relevant_changed_files(orchestrator.UNITS["xian-vm-core"], None) == change


@pytest.fixture
def wheel_stack(tmp_path):
    stack = tmp_path / "xian-stack"
    source = tmp_path / "xian-contracting/packages"
    for name in orchestrator.inputs.RUST_WHEELS:
        (source / name).mkdir(parents=True)
        (source / name / "Cargo.lock").write_text(name)
    return stack


def test_wheel_inputs_follow_final_commit_and_never_overwrite_corruption(wheel_stack):
    stack = wheel_stack
    ref = "9" * 40
    changed = orchestrator.inputs.wheel_inputs(stack, ref)
    assert len(changed) == 3
    assert orchestrator.inputs.wheel_inputs(stack, ref) == set()
    lock = stack / "release/rust-inputs" / ref / "xian-vm-core.lock"
    lock.write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        orchestrator.inputs.wheel_inputs(stack, ref)
    assert lock.read_text() == "changed"


def test_sync_consumer_locks_and_checkout_pins(tmp_path):
    root = tmp_path / "xian-dex-automation"
    ci = root / ".github/workflows/ci.yml"
    ci.parent.mkdir(parents=True)
    providers = {"xian-contracting": "c" * 40, "xian-py": "d" * 40}
    ci.write_text(
        "".join(
            f"  repository: xian-technology/{k}\n  ref: {'1' * 40}\n  path: {k}\n"
            for k in providers
        )
    )
    lock = root / "uv.lock"
    lock.write_text(
        '[[package]]\nname = "xian-tech-py"\nversion = "0.7.0"\n'
        'source = { editable = "../xian-py" }\n'
    )
    plan = orchestrator.ReleasePlan(
        orchestrator.UNITS["xian-py"], None, None, None, "0.7.1", "bump", [], ""
    )
    plans = {"xian-py": plan}
    assert orchestrator._sync_repo(root, providers, plans) == {ci, lock}
    assert all(v in ci.read_text() for v in providers.values())
    assert tomllib.loads(lock.read_text())["package"][0]["version"] == "0.7.1"
    assert orchestrator._sync_repo(root, providers, plans) == set()
    ci.write_text(ci.read_text().replace("d" * 40, "main"))
    with pytest.raises(ValueError, match="literal checkout"):
        orchestrator._sync_repo(root, providers, plans)


@pytest.fixture
def native_consumers(tmp_path):
    """The linter builds the compiler from a Git commit, the node from the next folder."""
    for crate, version in (("xian-compiler-core", "0.4.0"), ("xian-vm-core", "0.5.0")):
        folder = tmp_path / "xian-contracting/packages" / crate
        folder.mkdir(parents=True)
        (folder / "Cargo.toml").write_text(f'[package]\nname = "{crate}"\nversion = "{version}"\n')
    url = "https://github.com/xian-technology/xian-contracting.git"
    old = "1" * 40
    source = f'source = "git+{url}?rev={old}#{old}"\n'
    linter = tmp_path / "xian-linter"
    node = tmp_path / "xian-abci/native-app"
    crates = ("xian-compiler-core", "xian-vm-core")
    for folder, origin in ((linter, source), (node, "")):
        folder.mkdir(parents=True)
        (folder / "Cargo.lock").write_text(
            "".join(f'[[package]]\nname = "{c}"\nversion = "0.3.2"\n{origin}\n' for c in crates)
            + '[[package]]\nname = "other"\nversion = "0.3.2"\n'
        )
    (node / "Cargo.toml").write_text('xian-vm-core = { path = "../../xian-contracting" }\n')
    (linter / "Cargo.toml").write_text(f'xian-vm-core = {{ git = "{url}", rev = "{old}" }}\n')
    packages = {c: {"version": "0.3.2", "path": f"packages/{c}/Cargo.toml"} for c in crates}
    manifest = {"components": {"xian-contracting": {"ref": old, "packages": packages}}}
    (linter / "release-manifest.json").write_text(json.dumps(manifest))
    return linter, node


def test_the_linter_checks_with_the_compiler_of_the_release(native_consumers):
    linter, _ = native_consumers
    refs = {"xian-contracting": "c" * 40}
    files = {linter / name for name in ("Cargo.toml", "Cargo.lock", "release-manifest.json")}

    assert orchestrator._sync_repo(linter, refs, {}) == files
    for file in files:
        assert "1" * 40 not in file.read_text()
        assert "c" * 40 in file.read_text()
    packages = tomllib.loads((linter / "Cargo.lock").read_text())["package"]
    assert [package["version"] for package in packages] == ["0.4.0", "0.5.0", "0.3.2"]
    pinned = json.loads((linter / "release-manifest.json").read_text())["components"]
    assert pinned["xian-contracting"]["packages"]["xian-vm-core"]["version"] == "0.5.0"
    assert orchestrator._sync_repo(linter, refs, {}) == set()


def test_the_native_node_locks_the_vm_of_the_release(native_consumers):
    _, node = native_consumers
    refs = {"xian-contracting": "c" * 40}

    assert orchestrator.inputs.native_sources(node.parent, refs) == {node / "Cargo.lock"}
    packages = tomllib.loads((node / "Cargo.lock").read_text())["package"]
    assert [package["version"] for package in packages] == ["0.4.0", "0.5.0", "0.3.2"]
    assert orchestrator.inputs.native_sources(node.parent, refs) == set()


def test_a_native_lock_without_the_vm_is_refused(native_consumers):
    linter, _ = native_consumers
    (linter / "Cargo.lock").write_text("version = 4\n")
    with pytest.raises(ValueError, match="xian-compiler-core"):
        orchestrator.inputs.native_sources(linter, {"xian-contracting": "c" * 40})


@pytest.mark.parametrize(("name", "folder"), [("xian-linter", "."), ("xian-abci", "native-app")])
def test_native_locks_are_checked_against_the_local_commits(tmp_path, name, folder):
    root = tmp_path / name
    root.mkdir()
    (root / "uv.lock").write_text("")
    with patch.object(orchestrator, "run") as run:
        orchestrator._check_locks(root)
    (cargo,) = [call for call in run.call_args_list if call.args[0][0] == "cargo"]
    assert "--locked" in cargo.args[0]
    assert cargo.kwargs["cwd"] == root / folder
    # The commit of the linter is not on GitHub before the push.
    assert str(orchestrator.REPOS["xian-contracting"].path) in str(cargo.kwargs["env"])


@pytest.mark.parametrize("provider", ["xian-compiler-core", "xian-vm-core"])
def test_a_new_compiler_releases_the_linter(provider):
    assert provider in orchestrator.UNITS["xian-linter"].trigger_units


def apply_release(plan, *, published):
    """The Git commands of `apply` for one SDK plan."""
    states = {plan.unit.repo: repo_state("a" * 40)}
    units = (plan.unit, orchestrator.UNITS["xian-compiler-core"])
    versions = {name: "0.2.1" for unit in units for name in unit.packages}
    with (
        patch.object(orchestrator, "verify_plan") as verify,
        patch.object(orchestrator, "package_versions", return_value=versions),
        patch.object(orchestrator, "latest_tag_for_unit", return_value="compiler-core-v0.2.1"),
        patch.object(orchestrator, "failed_release_run", side_effect=lambda _, tag: tag),
        patch.object(orchestrator, "run_git", return_value="") as git,
    ):
        try:
            orchestrator.apply_plan([plan], states, published=published)
        finally:
            verify.assert_called_once_with([plan], states)
            commands = [call.args[1:] for call in git.call_args_list]
    return commands


@pytest.mark.parametrize(
    ("missing", "tag"),
    [("@xian-tech/compiler", "compiler-core-v0.2.1"), ("@xian-tech/dex", "v0.2.1")],
)
def test_apply_reports_the_release_run_of_a_package_that_is_not_live(missing, tag):
    with pytest.raises(orchestrator.release_publish.PublishError, match=f"failed for .*: {tag}$"):
        apply_release(release_plan(), published=lambda name, _: name != missing)


def test_git_tag_uses_verified_commit_only():
    plan = release_plan()
    tag, push = apply_release(plan, published=lambda *_: True)
    assert tag[:4] == ("tag", "-a", plan.tag, "a" * 40)
    assert push == ("push", "origin", f"refs/tags/{plan.tag}")


def test_a_tag_that_was_not_pushed_is_removed_so_a_second_run_plans_it_again(release_repo):
    git = release_repo
    plan = release_plan()
    with (
        patch.dict(orchestrator.REPOS, {"xian-js": orchestrator.REPOS["xian-stack"]}),
        pytest.raises(orchestrator.ReleaseError, match="push"),
    ):
        orchestrator.push_tag(plan, git("rev-parse", "HEAD"))
    assert git("tag", "--list", plan.tag) == ""


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([], None),
        ([{"status": "in_progress", "conclusion": None, "html_url": "u"}], None),
        ([{"status": "completed", "conclusion": "success", "html_url": "u"}], None),
        ([{"status": "completed", "conclusion": "failure", "html_url": "u"}], "u"),
        ([{"status": "completed", "conclusion": "cancelled", "html_url": "u"}], "u"),
    ],
)
def test_only_a_finished_unsuccessful_release_run_counts_as_failed(runs, expected):
    unit = orchestrator.APPS["xian-nft-client"]
    with patch.object(
        orchestrator, "run_gh", return_value=json.dumps({"workflow_runs": runs})
    ) as gh:
        assert orchestrator.failed_release_run(unit, "client-v0.1.1") == expected
    (_, endpoint) = gh.call_args.args
    assert "xian-nft/actions/workflows/release-client.yml/runs?branch=client-v0.1.1" in endpoint


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [{"head_sha": "b" * 40, "conclusion": "success", "status": "completed"}],
        [{"head_sha": "a" * 40, "status": "in_progress"}],
    ],
)
def test_workflow_requires_completed_success_for_exact_sha(runs):
    with patch.object(orchestrator, "run_gh", return_value=json.dumps({"workflow_runs": runs})):
        with pytest.raises(orchestrator.ReleaseError, match="validate.yml"):
            orchestrator.ensure_workflows_green("xian-abci", "a" * 40)


def test_verify_rejects_moved_main_before_creating_tags():
    states = {name: repo_state("a" * 40) for name in ("xian-js", "xian-configs")}
    with (
        patch.object(orchestrator, "_sync_all"),
        patch.object(orchestrator, "ensure_changelogs"),
        patch.object(orchestrator, "ensure_github_checks_green"),
        patch.object(orchestrator, "ensure_workflows_green"),
        patch.object(orchestrator, "get_repo_state", return_value=repo_state("a" * 40)),
        patch.object(orchestrator, "run_git", return_value="b" * 40 + " refs/heads/main") as git,
        pytest.raises(orchestrator.ReleaseError, match="moved"),
    ):
        orchestrator.apply_plan([release_plan()], states)
    assert not any(c.args[1] in ("tag", "commit", "push") for c in git.call_args_list)


@pytest.mark.parametrize("field,value", [("schema_version", 1), ("contracting_ref", "a" * 40)])
def test_wrong_wheel_metadata_is_rejected(wheel_stack, field, value):
    stack = wheel_stack
    ref = "b" * 40
    orchestrator.inputs.wheel_inputs(stack, ref)
    metadata = stack / "release/rust-inputs" / ref / "inputs.json"
    data = json.loads(metadata.read_text())
    data[field] = value
    metadata.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="unexpected wheel inputs"):
        orchestrator.inputs.wheel_inputs(stack, ref)


def test_missing_consumer_lock_blocks_release(tmp_path):
    root = tmp_path / "xian-abci"
    root.mkdir()
    with pytest.raises(orchestrator.ReleaseError, match="uv.lock"):
        orchestrator._check_locks(root)
