#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import release_apps
import release_inputs as inputs
from release_manifest import (
    active_manifest_path,
    malachite_source_inputs,
    release_component_names,
    validate_manifest,
)

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class RepoConfig:
    name: str
    path: Path


@dataclass(frozen=True)
class ReleaseUnit:
    key: str
    repo: str
    display_name: str
    tag_glob: str
    tag_prefix: str
    include_prefixes: tuple[str, ...] = ()
    exclude_prefixes: tuple[str, ...] = ()
    trigger_units: tuple[str, ...] = ()
    after_units: tuple[str, ...] = ()
    stack_component: str | None = None


@dataclass
class RepoState:
    branch: str
    clean: bool
    head_sha: str
    origin_sha: str
    ahead: int
    behind: int


@dataclass(frozen=True)
class GithubCheckRun:
    name: str
    status: str
    conclusion: str | None
    url: str
    started_at: str
    completed_at: str
    database_id: int


@dataclass
class ReleasePlan:
    unit: ReleaseUnit
    latest_tag: str | None
    latest_version: str | None
    source_version: str | None
    target_version: str
    version_mode: str
    changed_files: list[str]
    reason: str
    stack_manifest_updates: dict[str, str] | None = None

    @property
    def tag(self) -> str:
        return f"{self.unit.tag_prefix}{self.target_version}"


REPOS = {
    name: RepoConfig(name=name, path=WORKSPACE_ROOT / name)
    for name in (
        "xian-contracting",
        "xian-py",
        "xian-abci",
        "xian-cli",
        "xian-linter",
        "xian-dex-automation",
        "xian-js",
        "xian-wallet-browser",
        "xian-stack",
        "xian-configs",
    )
}

XIAN_JS_PUBLISHABLE_PACKAGE_PATHS = (
    "packages/client",
    "packages/dex",
    "packages/provider",
    "packages/types",
    "packages/web-kit",
)


def _unshipped(*roots: str) -> tuple[str, ...]:
    """Files that no built Python package contains. A README change can wait for a release."""
    names = (
        ".github",
        "AGENTS.md",
        "README.md",
        "docs",
        "release-manifest.json",
        "tests",
        "uv.lock",
    )
    return tuple(f"{root}{name}" for root in roots or ("",) for name in names)


UNITS = {
    unit.key: unit
    for unit in (
        ReleaseUnit(
            key="xian-accounts",
            repo="xian-contracting",
            display_name="xian-tech-accounts",
            tag_glob="accounts-v*",
            tag_prefix="accounts-v",
            include_prefixes=("packages/xian-accounts/",),
            exclude_prefixes=_unshipped("packages/xian-accounts/"),
            stack_component="xian-contracting",
        ),
        ReleaseUnit(
            key="xian-runtime-types",
            repo="xian-contracting",
            display_name="xian-tech-runtime-types",
            tag_glob="runtime-types-v*",
            tag_prefix="runtime-types-v",
            include_prefixes=("packages/xian-runtime-types/",),
            exclude_prefixes=_unshipped("packages/xian-runtime-types/"),
            stack_component="xian-contracting",
        ),
        ReleaseUnit(
            key="xian-compiler-core",
            repo="xian-contracting",
            display_name="xian-tech-compiler-core",
            tag_glob="compiler-core-v*",
            tag_prefix="compiler-core-v",
            include_prefixes=(
                "packages/xian-compiler-core/",
                "packages/xian-contract-abi/",
                "packages/xian-numeric/",
            ),
            exclude_prefixes=_unshipped(
                "packages/xian-compiler-core/",
                "packages/xian-contract-abi/",
                "packages/xian-numeric/",
            ),
            stack_component="xian-contracting",
        ),
        ReleaseUnit(
            key="xian-vm-core",
            repo="xian-contracting",
            display_name="xian-tech-vm-core",
            tag_glob="vm-core-v*",
            tag_prefix="vm-core-v",
            include_prefixes=(
                "packages/xian-vm-core/",
                "packages/xian-contract-abi/",
                "packages/xian-compiler-core/Cargo.toml",
                "packages/xian-compiler-core/src/",
                "packages/xian-compiler-core/patches/",
                "packages/xian-fastpath-core/",
                "packages/xian-numeric/",
                "packages/xian-matrict/",
            ),
            exclude_prefixes=_unshipped(
                "packages/xian-vm-core/",
                "packages/xian-contract-abi/",
                "packages/xian-fastpath-core/",
                "packages/xian-numeric/",
                "packages/xian-matrict/",
            ),
            stack_component="xian-contracting",
        ),
        ReleaseUnit(
            key="xian-contracting",
            repo="xian-contracting",
            display_name="xian-tech-contracting",
            tag_glob="contracting-v*",
            tag_prefix="contracting-v",
            exclude_prefixes=("packages/", *_unshipped()),
            stack_component="xian-contracting",
        ),
        ReleaseUnit(
            key="xian-py",
            repo="xian-py",
            display_name="xian-tech-py",
            tag_glob="v*",
            tag_prefix="v",
            exclude_prefixes=_unshipped(),
            stack_component="xian-py",
        ),
        ReleaseUnit(
            key="xian-abci",
            repo="xian-abci",
            display_name="xian-tech-abci",
            tag_glob="v*",
            tag_prefix="v",
            exclude_prefixes=_unshipped(),
            stack_component="xian-abci",
        ),
        ReleaseUnit(
            key="xian-cli",
            repo="xian-cli",
            display_name="xian-tech-cli",
            tag_glob="v*",
            tag_prefix="v",
            exclude_prefixes=_unshipped(),
        ),
        ReleaseUnit(
            key="xian-linter",
            repo="xian-linter",
            display_name="xian-tech-linter",
            tag_glob="v*",
            tag_prefix="v",
            exclude_prefixes=_unshipped(),
        ),
        ReleaseUnit(
            key="xian-js",
            repo="xian-js",
            display_name="xian-js",
            stack_component="xian-js",
            tag_glob="v*",
            tag_prefix="v",
            exclude_prefixes=(
                ".github/",
                "README.md",
                "docs/",
            ),
        ),
        ReleaseUnit(
            key="xian-wallet-browser",
            repo="xian-wallet-browser",
            display_name="xian-wallet-browser",
            tag_glob="v*",
            tag_prefix="v",
            trigger_units=("xian-js",),
        ),
        ReleaseUnit(
            key="xian-stack",
            repo="xian-stack",
            display_name="xian-stack",
            tag_glob="v*",
            tag_prefix="v",
            exclude_prefixes=(
                "README.md",
                "docs/",
                "scripts/README.md",
                "scripts/release_apps.py",
                "scripts/release_inputs.py",
                "scripts/release_orchestrator.py",
                "tests/",
            ),
        ),
    )
}


RELEASE_ORDER = (
    "xian-accounts",
    "xian-runtime-types",
    "xian-compiler-core",
    "xian-vm-core",
    "xian-contracting",
    "xian-py",
    "xian-abci",
    "xian-cli",
    "xian-linter",
    "xian-js",
    "xian-wallet-browser",
    "xian-stack",
)

# Released from their own repositories. The plan lists them, and their owner tags them.
APPS = {
    unit.key: unit
    for unit in (
        ReleaseUnit(
            key="xian-vm-wasm",
            repo="xian-contracting",
            display_name="@xian-tech/vm",
            tag_glob="vm-wasm-v*",
            tag_prefix="vm-wasm-v",
            include_prefixes=UNITS["xian-vm-core"].include_prefixes,
            exclude_prefixes=UNITS["xian-vm-core"].exclude_prefixes,
            after_units=("xian-vm-core",),
        ),
        *(
            ReleaseUnit(
                key=name,
                repo=name,
                display_name=name,
                tag_glob="v*",
                tag_prefix="v",
                exclude_prefixes=_unshipped(),
                after_units=after,
            )
            for name, after in (
                ("xian-wallet-cli", ()),
                ("xian-wallet-mobile", ("xian-js",)),
                ("xian-hub-web", ()),
                ("xian-mcp-server", ()),
                ("xian-dex", ("xian-js",)),
                ("xian-bridge", ()),
                ("xian-tg-bot", ()),
                # The stack pins this commit, so a new version comes after it.
                ("xian-dex-automation", ("xian-stack",)),
                ("xian-deploy", ("xian-stack",)),
            )
        ),
    )
}

# These follow package releases without a release of their own.
CONSUMERS = (
    "xian-contracts",
    "xian-dao",
    "xian-governance-web",
    "xian-ide-web",
    "xian-nft",
    "xian-playground-web",
    "xian-stable-protocol",
    "xian-technology-web",
    "xian-xips",
)

NPM_PACKAGES = {
    "xian-js": tuple(f"@xian-tech/{Path(p).name}" for p in XIAN_JS_PUBLISHABLE_PACKAGE_PATHS),
    "xian-compiler-core": ("@xian-tech/compiler",),
    "xian-vm-wasm": ("@xian-tech/vm",),
}

SEMVER_RE = re.compile(
    r"^(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z.-]+))?$"
)
PYPROJECT_VERSION_RE = re.compile(r'^version = "([^"]+)"$', re.MULTILINE)
MODULE_VERSION_RE = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)
GITHUB_OWNER = "xian-technology"
GREEN_CHECK_CONCLUSIONS = {"success", "neutral", "skipped"}


class ReleaseError(RuntimeError):
    pass


def run(
    args: list[str],
    *,
    cwd: Path,
    capture: bool = True,
) -> str:
    result = subprocess.run(
        args,
        cwd=cwd,
        check=False,
        capture_output=capture,
        text=True,
    )
    if result.returncode != 0:
        stderr = result.stderr.strip() if result.stderr else ""
        stdout = result.stdout.strip() if result.stdout else ""
        detail = stderr or stdout or "command failed"
        raise ReleaseError(f"{cwd.name}: {' '.join(args)} -> {detail}")
    return result.stdout.strip() if capture else ""


def run_git(repo: RepoConfig, *args: str, capture: bool = True) -> str:
    return run(["git", *args], cwd=repo.path, capture=capture)


def run_gh(*args: str) -> str:
    return run(["gh", *args], cwd=WORKSPACE_ROOT)


def repo_config(name: str) -> RepoConfig:
    return REPOS.get(name) or RepoConfig(name, WORKSPACE_ROOT / name)


def fetch_repo(repo: RepoConfig) -> None:
    run_git(repo, "fetch", "--tags", "origin", capture=False)


def get_repo_state(repo: RepoConfig) -> RepoState:
    branch = run_git(repo, "branch", "--show-current")
    clean = run_git(repo, "status", "--porcelain") == ""
    head_sha = run_git(repo, "rev-parse", "HEAD")
    origin_sha = run_git(repo, "rev-parse", "origin/main")
    ahead_raw, behind_raw = run_git(
        repo, "rev-list", "--left-right", "--count", "HEAD...origin/main"
    ).split()
    return RepoState(
        branch=branch,
        clean=clean,
        head_sha=head_sha,
        origin_sha=origin_sha,
        ahead=int(ahead_raw),
        behind=int(behind_raw),
    )


def latest_tag_for_unit(unit: ReleaseUnit) -> str | None:
    repo = repo_config(unit.repo)
    try:
        latest_tag = run_git(
            repo, "describe", "--tags", "--abbrev=0", "--match", unit.tag_glob, "origin/main"
        )
    except ReleaseError:
        return None

    base_version, separator, _ = latest_tag.removeprefix(unit.tag_prefix).partition("-")
    if not separator:
        return latest_tag

    # Git can prefer an annotated candidate when both tags name the same commit.
    stable_tag = f"{unit.tag_prefix}{base_version}"
    promoted = run_git(repo, "tag", "--points-at", f"{latest_tag}^{{commit}}", "--list", stable_tag)
    return promoted or latest_tag


def tag_exists(repo: RepoConfig, tag: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"],
        cwd=repo.path,
        check=False,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def path_matches_prefix(path: str, prefix: str) -> bool:
    normalized = prefix.rstrip("/")
    return path == normalized or path.startswith(f"{normalized}/")


def list_changed_files(repo: RepoConfig, latest_tag: str | None) -> list[str]:
    if latest_tag is None:
        output = run_git(repo, "ls-tree", "-r", "--name-only", "-z", "origin/main")
    else:
        # A move across release-unit boundaries affects both the old and new paths.
        output = run_git(
            repo, "diff", "--no-renames", "--name-only", "-z", f"{latest_tag}..origin/main"
        )
    return output.split("\0")[:-1]


def relevant_changed_files(unit: ReleaseUnit, latest_tag: str | None) -> list[str]:
    files = list_changed_files(repo_config(unit.repo), latest_tag)
    selected: list[str] = []
    for path in files:
        if unit.include_prefixes and not any(
            path_matches_prefix(path, prefix) for prefix in unit.include_prefixes
        ):
            continue
        if any(path_matches_prefix(path, prefix) for prefix in unit.exclude_prefixes):
            continue
        selected.append(path)
    return selected


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _version_pattern(path: Path) -> re.Pattern[str]:
    return MODULE_VERSION_RE if path.suffix == ".py" else PYPROJECT_VERSION_RE


def read_package_version(path: Path) -> str:
    match = _version_pattern(path).search(read_text(path))
    if not match:
        raise ReleaseError(f"{path}: version not found")
    return match.group(1)


def set_package_version(path: Path, version: str) -> bool:
    text = read_text(path)
    pattern = _version_pattern(path)
    key = "__version__" if pattern is MODULE_VERSION_RE else "version"
    updated, count = pattern.subn(f'{key} = "{version}"', text, count=1)
    if count != 1:
        raise ReleaseError(f"{path}: failed to update {key}")
    if updated == text:
        return False
    write_text(path, updated)
    return True


def read_json(path: Path) -> dict:
    return json.loads(read_text(path))


def write_json(path: Path, payload: dict) -> None:
    write_text(path, json.dumps(payload, indent=2) + "\n")


def set_json_version(path: Path, version: str) -> bool:
    payload = read_json(path)
    if payload.get("version") == version:
        return False
    payload["version"] = version
    write_json(path, payload)
    return True


def chrome_extension_version(version: str) -> str:
    parsed = parse_semver(version)
    if parsed.prerelease is None:
        build = 65535
    else:
        channel = str(parsed.prerelease[0])
        offsets = {"alpha": 10000, "beta": 20000, "rc": 30000}
        if channel not in offsets:
            raise ReleaseError(f"Unsupported Chrome extension prerelease channel: {channel}")
        number = parsed.prerelease[-1] if isinstance(parsed.prerelease[-1], int) else 1
        build = offsets[channel] + number
    if build > 65535:
        raise ReleaseError(f"Chrome extension build component is too large for {version}")
    return f"{parsed.major}.{parsed.minor}.{parsed.patch}.{build}"


def set_chrome_manifest_version(path: Path, version: str) -> bool:
    payload = read_json(path)
    chrome_version = chrome_extension_version(version)
    if payload.get("version") == chrome_version and payload.get("version_name") == version:
        return False
    payload["version"] = chrome_version
    payload["version_name"] = version
    write_json(path, payload)
    return True


def update_json_dependencies(path: Path, updates: dict[str, str]) -> bool:
    payload = read_json(path)
    changed = False
    for field in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        values = payload.get(field)
        if not isinstance(values, dict):
            continue
        for name, version in updates.items():
            if name in values and values[name] != version:
                values[name] = version
                changed = True
    if changed:
        write_json(path, payload)
    return changed


def update_lock_version(path: Path, project_name: str, version: str) -> bool:
    pattern = re.compile(
        rf'(\[\[package\]\]\nname = "{re.escape(project_name)}"\nversion = ")([^"]+)(")',
        re.MULTILINE,
    )
    text = read_text(path)
    updated, count = pattern.subn(rf"\g<1>{version}\3", text, count=1)
    if count != 1:
        raise ReleaseError(f"{path}: failed to update {project_name} version")
    if updated == text:
        return False
    write_text(path, updated)
    return True


def update_package_lock(
    path: Path,
    *,
    root_version: str | None = None,
    package_versions: dict[str, str] | None = None,
    dependency_updates: dict[str, dict[str, str]] | None = None,
) -> bool:
    payload = read_json(path)
    changed = False

    if root_version is not None and payload.get("version") != root_version:
        payload["version"] = root_version
        changed = True

    packages = payload.get("packages")
    if not isinstance(packages, dict):
        raise ReleaseError(f"{path}: package-lock missing packages map")

    if root_version is not None:
        root_entry = packages.get("")
        if isinstance(root_entry, dict) and root_entry.get("version") != root_version:
            root_entry["version"] = root_version
            changed = True

    for package_path, version in (package_versions or {}).items():
        entry = packages.get(package_path)
        if isinstance(entry, dict) and entry.get("version") != version:
            entry["version"] = version
            changed = True

    for package_path, updates in (dependency_updates or {}).items():
        entry = packages.get(package_path)
        if not isinstance(entry, dict):
            continue
        for field in (
            "dependencies",
            "devDependencies",
            "peerDependencies",
            "optionalDependencies",
        ):
            values = entry.get(field)
            if not isinstance(values, dict):
                continue
            for name, version in updates.items():
                if name in values and values[name] != version:
                    values[name] = version
                    changed = True

    if changed:
        write_json(path, payload)
    return changed


def ensure_matching_versions(label: str, versions: dict[str, str]) -> str:
    unique = sorted(set(versions.values()))
    if len(unique) != 1:
        formatted = ", ".join(f"{path}={value}" for path, value in sorted(versions.items()))
        raise ReleaseError(f"{label}: version mismatch ({formatted})")
    return unique[0]


def read_source_version(unit: ReleaseUnit) -> str | None:
    repo_path = REPOS[unit.repo].path
    if unit.key == "xian-abci":
        return read_package_version(repo_path / "src/abci/__init__.py")
    if unit.key == "xian-js":
        return ensure_matching_versions(
            "xian-js",
            {
                "package.json": read_json(repo_path / "package.json")["version"],
                **{
                    f"{package_path}/package.json": read_json(
                        repo_path / package_path / "package.json"
                    )["version"]
                    for package_path in XIAN_JS_PUBLISHABLE_PACKAGE_PATHS
                },
            },
        )
    if unit.key == "xian-wallet-browser":
        extension_manifest = read_json(repo_path / "apps/wallet-extension/public/manifest.json")
        return ensure_matching_versions(
            "xian-wallet-browser",
            {
                "package.json": read_json(repo_path / "package.json")["version"],
                "packages/wallet-core/package.json": read_json(
                    repo_path / "packages/wallet-core/package.json"
                )["version"],
                "apps/wallet-extension/package.json": read_json(
                    repo_path / "apps/wallet-extension/package.json"
                )["version"],
                "apps/wallet-extension/public/manifest.json version_name": extension_manifest.get(
                    "version_name", extension_manifest["version"]
                ),
            },
        )
    if unit.key == "xian-stack":
        return None
    if unit.key == "xian-compiler-core":
        return ensure_matching_versions(
            "xian-compiler-core",
            {
                "packages/xian-compiler-core/pyproject.toml": read_package_version(
                    repo_path / "packages/xian-compiler-core/pyproject.toml"
                ),
                "packages/xian-compiler-core/npm/package.json": read_json(
                    repo_path / "packages/xian-compiler-core/npm/package.json"
                )["version"],
            },
        )
    if unit.key in {"xian-accounts", "xian-runtime-types", "xian-vm-core"}:
        package_dir = {
            "xian-accounts": "packages/xian-accounts",
            "xian-runtime-types": "packages/xian-runtime-types",
            "xian-vm-core": "packages/xian-vm-core",
        }[unit.key]
        return read_package_version(repo_path / package_dir / "pyproject.toml")
    return read_package_version(repo_path / "pyproject.toml")


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str | int, ...] | None


def parse_semver(version: str) -> SemVer:
    match = SEMVER_RE.fullmatch(version)
    if not match:
        raise ReleaseError(f"Unsupported version format: {version}")
    prerelease_text = match.group("prerelease")
    prerelease: tuple[str | int, ...] | None = None
    if prerelease_text is not None:
        parts: list[str | int] = []
        for part in prerelease_text.split("."):
            if part.isdigit():
                parts.append(int(part))
            else:
                parts.append(part)
        prerelease = tuple(parts)
    return SemVer(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        prerelease=prerelease,
    )


def compare_semver(left: str, right: str) -> int:
    left_version = parse_semver(left)
    right_version = parse_semver(right)
    left_core = (left_version.major, left_version.minor, left_version.patch)
    right_core = (right_version.major, right_version.minor, right_version.patch)
    if left_core != right_core:
        return 1 if left_core > right_core else -1
    if left_version.prerelease is None and right_version.prerelease is None:
        return 0
    if left_version.prerelease is None:
        return 1
    if right_version.prerelease is None:
        return -1
    for left_part, right_part in zip(left_version.prerelease, right_version.prerelease):
        if left_part == right_part:
            continue
        if isinstance(left_part, int) and isinstance(right_part, int):
            return 1 if left_part > right_part else -1
        if isinstance(left_part, int):
            return -1
        if isinstance(right_part, int):
            return 1
        return 1 if left_part > right_part else -1
    if len(left_version.prerelease) == len(right_version.prerelease):
        return 0
    return 1 if len(left_version.prerelease) > len(right_version.prerelease) else -1


def format_semver(version: SemVer) -> str:
    base = f"{version.major}.{version.minor}.{version.patch}"
    if version.prerelease is None:
        return base
    suffix = ".".join(str(part) for part in version.prerelease)
    return f"{base}-{suffix}"


def bump_stable_version(version: str, bump: str) -> str:
    parsed = parse_semver(version)
    if bump == "patch" and parsed.prerelease is not None:
        return format_semver(strip_prerelease(parsed))
    return format_semver(bump_semver_core(parsed, bump))


def strip_prerelease(version: SemVer) -> SemVer:
    return SemVer(
        major=version.major,
        minor=version.minor,
        patch=version.patch,
        prerelease=None,
    )


def bump_semver_core(version: SemVer, bump: str) -> SemVer:
    if bump == "major":
        return SemVer(version.major + 1, 0, 0, None)
    if bump == "minor":
        return SemVer(version.major, version.minor + 1, 0, None)
    return SemVer(version.major, version.minor, version.patch + 1, None)


def prerelease_number(version: SemVer, channel: str) -> int:
    prerelease = version.prerelease
    if prerelease and prerelease[0] == channel and isinstance(prerelease[-1], int):
        return prerelease[-1] + 1
    return 1


def make_prerelease(base: SemVer, channel: str, number: int) -> str:
    return format_semver(
        SemVer(
            major=base.major,
            minor=base.minor,
            patch=base.patch,
            prerelease=(channel, number),
        )
    )


def version_from_tag(unit: ReleaseUnit, tag: str | None) -> str | None:
    if tag is None:
        return None
    if not tag.startswith(unit.tag_prefix):
        raise ReleaseError(f"{unit.key}: tag {tag} does not match prefix {unit.tag_prefix}")
    return tag[len(unit.tag_prefix) :]


def choose_target_version(
    unit: ReleaseUnit,
    latest_version: str | None,
    source_version: str | None,
    bump: str,
    prerelease_channel: str | None = None,
) -> tuple[str, str]:
    if prerelease_channel is not None:
        return choose_prerelease_target_version(
            unit,
            latest_version,
            source_version,
            bump,
            prerelease_channel,
        )

    if unit.key == "xian-stack":
        if latest_version is None:
            raise ReleaseError("xian-stack requires at least one existing tag")
        return bump_stable_version(latest_version, bump), "bump"

    if source_version is None:
        raise ReleaseError(f"{unit.key}: source version is required")
    if latest_version is not None:
        comparison = compare_semver(source_version, latest_version)
        if comparison < 0:
            raise ReleaseError(
                f"{unit.key}: source version {source_version} is behind latest tag {latest_version}"
            )
        if comparison == 0:
            return bump_stable_version(latest_version, bump), "bump"

    mode = "initial" if latest_version is None else "prebumped"
    return format_semver(strip_prerelease(parse_semver(source_version))), mode


def choose_prerelease_target_version(
    unit: ReleaseUnit,
    latest_version: str | None,
    source_version: str | None,
    bump: str,
    channel: str,
) -> tuple[str, str]:
    if unit.key == "xian-stack":
        if latest_version is None:
            raise ReleaseError("xian-stack requires at least one existing tag")
        latest = parse_semver(latest_version)
        if latest.prerelease is None:
            base = bump_semver_core(latest, bump)
        else:
            base = strip_prerelease(latest)
        return make_prerelease(base, channel, prerelease_number(latest, channel)), f"{channel}-bump"

    if source_version is None:
        raise ReleaseError(f"{unit.key}: source version is required")

    source = parse_semver(source_version)
    if latest_version is None:
        return make_prerelease(strip_prerelease(source), channel, 1), f"{channel}-initial"

    comparison = compare_semver(source_version, latest_version)
    if comparison < 0:
        raise ReleaseError(
            f"{unit.key}: source version {source_version} is behind latest tag {latest_version}"
        )

    latest = parse_semver(latest_version)
    if comparison == 0:
        base = bump_semver_core(latest, bump)
        return make_prerelease(base, channel, 1), f"{channel}-bump"

    if source.prerelease and source.prerelease[0] == channel:
        return source_version, f"{channel}-prebumped"
    return make_prerelease(strip_prerelease(source), channel, 1), f"{channel}-prebumped"


def build_stack_manifest_updates(plans_by_key: dict[str, ReleasePlan]) -> dict[str, str]:
    manifest_path = active_manifest_path(REPOS["xian-stack"].path)
    current_manifest = json.loads(read_text(manifest_path))
    validate_manifest(current_manifest)
    current_components = current_manifest["components"]

    updates: dict[str, str] = {}

    for component in release_component_names(current_components):
        repo_name = component
        target_sha = run_git(REPOS[repo_name], "rev-parse", "origin/main")

        if component in {"xian-abci", "xian-py", "xian-js"} and component in plans_by_key:
            target_sha = run_git(REPOS[repo_name], "rev-parse", "HEAD")
        if component == "xian-contracting":
            contracting_units = {
                "xian-accounts",
                "xian-runtime-types",
                "xian-compiler-core",
                "xian-vm-core",
                "xian-contracting",
            }
            if contracting_units.intersection(plans_by_key):
                target_sha = run_git(REPOS["xian-contracting"], "rev-parse", "HEAD")

        current_ref = current_components[component]["ref"]
        if current_ref != target_sha:
            updates[component] = target_sha

    return updates


def stack_dependency_reasons(
    plans_by_key: dict[str, ReleasePlan], manifest_updates: dict[str, str]
) -> list[str]:
    reasons = []
    if manifest_updates:
        refs = ", ".join(f"{name}@{sha[:12]}" for name, sha in sorted(manifest_updates.items()))
        recipe = active_manifest_path(REPOS["xian-stack"].path)
        reasons.append(f"{recipe.name} will advance {refs}")
    future_releases = sorted(
        {
            plan.unit.stack_component
            for plan in plans_by_key.values()
            if plan.unit.stack_component in {"xian-abci", "xian-contracting", "xian-py", "xian-js"}
        }
    )
    if future_releases:
        reasons.append("upstream release commits will advance " + ", ".join(future_releases))
    return reasons


def release_change_reasons(
    latest_tag: str | None,
    latest_version: str | None,
    changed_files: list[str],
    *,
    promote_prereleases: bool,
) -> list[str]:
    if changed_files:
        if latest_tag is None:
            return [f"{len(changed_files)} tracked file(s) present for initial release"]
        return [f"{len(changed_files)} file(s) changed since {latest_tag}"]
    if promote_prereleases and latest_version is not None and "-" in latest_version:
        return [f"promote prerelease {latest_tag}"]
    return []


def plan_release_unit(
    unit: ReleaseUnit,
    plans_by_key: dict[str, ReleasePlan],
    *,
    bump: str,
    prerelease_channel: str | None,
    force_all: bool,
) -> ReleasePlan | None:
    latest_tag = latest_tag_for_unit(unit)
    latest_version = version_from_tag(unit, latest_tag)
    changed_files = relevant_changed_files(unit, latest_tag)
    reason_parts = release_change_reasons(
        latest_tag,
        latest_version,
        changed_files,
        promote_prereleases=prerelease_channel is None and bump == "patch",
    )
    manifest_updates = None
    is_stack = unit.key == "xian-stack"
    if is_stack:
        manifest_updates = build_stack_manifest_updates(plans_by_key)
        reason_parts.extend(stack_dependency_reasons(plans_by_key, manifest_updates))
    else:
        reason_parts.extend(
            f"{key} will release {plans_by_key[key].target_version}"
            for key in unit.trigger_units
            if key in plans_by_key
        )

    if not reason_parts:
        if not force_all:
            return None
        reason_parts.append("forced release requested")

    source_version = None if is_stack else read_source_version(unit)
    target_version, version_mode = choose_target_version(
        unit,
        latest_version,
        source_version,
        bump,
        prerelease_channel,
    )
    plan = ReleasePlan(
        unit=unit,
        latest_tag=latest_tag,
        latest_version=latest_version,
        source_version=source_version,
        target_version=target_version,
        version_mode=version_mode,
        changed_files=changed_files,
        reason="; ".join(reason_parts),
        stack_manifest_updates=manifest_updates,
    )
    if tag_exists(REPOS[unit.repo], plan.tag):
        raise ReleaseError(f"{unit.key}: tag {plan.tag} already exists")
    return plan


def plan_releases(
    repo_states: dict[str, RepoState],
    *,
    bump: str,
    prerelease_channel: str | None = None,
    force_all: bool = False,
    skip_units: set[str] | None = None,
) -> list[ReleasePlan]:
    plans_by_key: dict[str, ReleasePlan] = {}
    skipped = skip_units or set()

    for key in RELEASE_ORDER:
        if key in skipped:
            continue
        plan = plan_release_unit(
            UNITS[key],
            plans_by_key,
            bump=bump,
            prerelease_channel=prerelease_channel,
            force_all=force_all,
        )
        if plan is not None:
            plans_by_key[key] = plan

    return list(plans_by_key.values())


def record_change(changed_paths: set[Path], path: Path, changed: bool) -> None:
    if changed:
        changed_paths.add(path)


def _python_version(version: str) -> str:
    return version.replace("-alpha.", "a").replace("-beta.", "b").replace("-rc.", "rc")


def _package_locks(root: Path, project: str, version: str) -> set[Path]:
    """Keep local releases in step with every lock in their owning repository."""
    changed = set()
    for path in (root / "uv.lock", *root.glob("packages/*/uv.lock")):
        if not path.is_file():
            continue
        packages = tomllib.loads(read_text(path))["package"]
        if any(
            pkg["name"] == project and ("directory" in pkg["source"] or "editable" in pkg["source"])
            for pkg in packages
        ):
            record_change(
                changed, path, update_lock_version(path, project, _python_version(version))
            )
    return changed


def _stack_lock_versions(path: Path, updates: dict[str, str]) -> dict[str, str]:
    """Read each changed path dependency from the selected commit, even in a dirty workspace."""
    versions = {}
    for package in tomllib.loads(read_text(path))["package"]:
        source = package["source"]
        location = source.get("directory") or source.get("editable")
        if "version" not in package or not location or not location.startswith("../"):
            continue
        _, component, *subdir = Path(location).parts
        if component not in updates:
            continue
        file = Path(*subdir, "pyproject.toml").as_posix()
        metadata = run_git(REPOS[component], "show", f"{updates[component]}:{file}")
        project = tomllib.loads(metadata)["project"]
        if project["name"] != package["name"]:
            raise ReleaseError(f"{component}/{file} does not provide {package['name']}")
        versions[package["name"]] = _python_version(project["version"])
    return versions


def _sdk_type_dependencies(version: str) -> dict[str, dict[str, str]]:
    return {
        f"packages/{name}": {"@xian-tech/types": version} for name in ("client", "dex", "provider")
    }


def _sync_npm(
    root: Path,
    version: str,
    packages: dict[str, str],
    dependencies: dict[str, dict[str, str]],
) -> set[Path]:
    changed = set()
    for package in ("", *packages):
        if package.startswith("../"):
            # Linked workspace metadata belongs only in the lock, never edit the sibling.
            continue
        path = root / package / "package.json"
        record_change(changed, path, set_json_version(path, version))
    for package, updates in dependencies.items():
        if not package.startswith("../"):
            path = root / package / "package.json"
            record_change(changed, path, update_json_dependencies(path, updates))
    lock = root / "package-lock.json"
    updated = update_package_lock(
        lock, root_version=version, package_versions=packages, dependency_updates=dependencies
    )
    record_change(changed, lock, updated)
    return changed


def _sync_sdk(root: Path, version: str) -> set[Path]:
    packages = dict.fromkeys(XIAN_JS_PUBLISHABLE_PACKAGE_PATHS, version)
    dependencies = {
        **_sdk_type_dependencies(version),
        "examples/browser-dapp": {"@xian-tech/client": version, "@xian-tech/provider": version},
        "packages/web-kit": {"@xian-tech/provider": version},
    }
    return _sync_npm(root, version, packages, dependencies)


def _sync_wallet(root: Path, version: str, sdk: ReleasePlan | None) -> set[Path]:
    sdk_version = sdk.target_version if sdk else read_source_version(UNITS["xian-js"])
    linked = {
        f"../xian-js/{key}": values for key, values in _sdk_type_dependencies(sdk_version).items()
    }
    packages = {
        **dict.fromkeys(linked, sdk_version),
        "apps/wallet-extension": version,
        "packages/wallet-core": version,
    }
    core = {"@xian-tech/client": sdk_version, "@xian-tech/provider": sdk_version}
    dependencies = {
        **linked,
        "packages/wallet-core": core,
        "apps/wallet-extension": {
            **core,
            "@xian-tech/dex": sdk_version,
            "@xian-tech/wallet-core": version,
        },
    }
    changed = _sync_npm(root, version, packages, dependencies)
    manifest = root / "apps/wallet-extension/public/manifest.json"
    record_change(changed, manifest, set_chrome_manifest_version(manifest, version))
    return changed


def _sync_stack(repo_path: Path, plans_by_key: dict[str, ReleasePlan], refs=None) -> set[Path]:
    changed_paths = set()
    manifest_path = active_manifest_path(repo_path)
    manifest = json.loads(read_text(manifest_path))
    validate_manifest(manifest)
    if refs is None:
        manifest_updates = build_stack_manifest_updates(plans_by_key)
    else:
        manifest_updates = {name: refs[name] for name in manifest["components"]}
    for component, ref in manifest_updates.items():
        manifest["components"][component]["ref"] = ref
    if "xian-abci" in manifest_updates:
        version, lock = malachite_source_inputs(
            REPOS["xian-abci"].path, manifest_updates["xian-abci"]
        )
        manifest["build"].update(malachite_version=version, malachite_cargo_lock_sha256=lock)
    validate_manifest(manifest)
    lock_path = repo_path / "uv.lock"
    if lock_path.is_file():
        for name, value in _stack_lock_versions(lock_path, manifest_updates).items():
            record_change(changed_paths, lock_path, update_lock_version(lock_path, name, value))
    updated = json.dumps(manifest, indent=2) + "\n"
    if updated != read_text(manifest_path):
        write_text(manifest_path, updated)
        changed_paths.add(manifest_path)
    return changed_paths


def _sync_linter(repo_path: Path, version: str) -> set[Path]:
    changed_paths = set()
    for filename in ("pyproject.toml", "Cargo.toml"):
        path = repo_path / filename
        record_change(changed_paths, path, set_package_version(path, version))
    for filename, package, locked_version in (
        ("Cargo.lock", "xian-linter", version),
        ("uv.lock", "xian-tech-linter", _python_version(version)),
    ):
        path = repo_path / filename
        record_change(changed_paths, path, update_lock_version(path, package, locked_version))
    return changed_paths


def _sync_python_package(root: Path, unit: ReleaseUnit, version: str) -> set[Path]:
    nested = unit.repo == "xian-contracting" and unit.key != unit.repo
    project = root / "packages" / unit.key if nested else root
    metadata = project / "pyproject.toml"
    changed = set()
    record_change(changed, metadata, set_package_version(metadata, version))
    changed.update(_package_locks(root, unit.display_name, version))
    return changed


def sync_unit_files(
    plan: ReleasePlan, plans_by_key: dict[str, ReleasePlan], *, root: Path | None = None
) -> list[Path]:
    unit = plan.unit
    root = root or REPOS[unit.repo].path
    version = plan.target_version
    if unit.key == "xian-js":
        return sorted(_sync_sdk(root, version))
    if unit.key == "xian-wallet-browser":
        return sorted(_sync_wallet(root, version, plans_by_key.get("xian-js")))
    if unit.key == "xian-stack":
        return sorted(_sync_stack(root, plans_by_key))
    if unit.key == "xian-linter":
        return sorted(_sync_linter(root, version))
    if unit.key == "xian-abci":
        module = root / "src/abci/__init__.py"
        return [module] if set_package_version(module, version) else []
    return sorted(_sync_python_package(root, unit, version))


def required_repos_for_apply(plans: list[ReleasePlan]) -> set[str]:
    required_repos = {"xian-configs"}
    required_repos.update(_release_order(plans))
    if "xian-abci" in required_repos:
        required_repos.add("xian-js")
    if any(plan.unit.key == "xian-wallet-browser" for plan in plans):
        required_repos.add("xian-js")
    return required_repos


def ensure_repo_ready(name: str, state: RepoState) -> None:
    problems = []
    if state.branch != "main":
        problems.append(f"branch is {state.branch}")
    if not state.clean:
        problems.append("working tree is dirty")
    if state.ahead != 0 or state.behind != 0 or state.head_sha != state.origin_sha:
        problems.append(f"ahead/behind is {state.ahead}/{state.behind}")
    if problems:
        raise ReleaseError(f"{name}: " + ", ".join(problems))


def ensure_apply_ready(repo_states: dict[str, RepoState], plans: list[ReleasePlan]) -> None:
    for repo_name in sorted(required_repos_for_apply(plans)):
        ensure_repo_ready(repo_name, repo_states[repo_name])


def _parse_github_check_run(check_run: dict) -> GithubCheckRun:
    database_id = check_run.get("id")
    conclusion = check_run.get("conclusion")
    return GithubCheckRun(
        name=str(check_run.get("name") or "<unnamed>"),
        status=str(check_run.get("status") or ""),
        conclusion=str(conclusion) if conclusion is not None else None,
        url=str(check_run.get("html_url") or check_run.get("details_url") or ""),
        started_at=str(check_run.get("started_at") or ""),
        completed_at=str(check_run.get("completed_at") or ""),
        database_id=database_id if isinstance(database_id, int) else 0,
    )


def github_check_runs(repo_name: str, sha: str) -> list[GithubCheckRun]:
    endpoint = f"repos/{GITHUB_OWNER}/{repo_name}/commits/{sha}/check-runs?per_page=100"
    output = run_gh("api", "--paginate", "--slurp", endpoint)
    try:
        pages = json.loads(output)
    except json.JSONDecodeError as exc:
        raise ReleaseError(f"{repo_name}: failed to parse GitHub check runs") from exc

    if not isinstance(pages, list):
        raise ReleaseError(f"{repo_name}: GitHub check run response must contain pages")
    check_runs = []
    for page in pages:
        page_runs = page.get("check_runs") if isinstance(page, dict) else None
        if not isinstance(page_runs, list):
            raise ReleaseError(f"{repo_name}: GitHub check run response is missing check_runs")
        check_runs.extend(page_runs)

    return [
        _parse_github_check_run(check_run)
        for check_run in check_runs
        if isinstance(check_run, dict)
    ]


def latest_check_runs_by_name(check_runs: list[GithubCheckRun]) -> list[GithubCheckRun]:
    latest: dict[str, GithubCheckRun] = {}
    for check_run in check_runs:
        previous = latest.get(check_run.name)
        sort_key = (
            check_run.completed_at or check_run.started_at,
            check_run.database_id,
        )
        previous_sort_key = (
            (previous.completed_at or previous.started_at, previous.database_id)
            if previous is not None
            else ("", 0)
        )
        if previous is None or sort_key > previous_sort_key:
            latest[check_run.name] = check_run
    return [latest[name] for name in sorted(latest)]


def ensure_github_checks_green(
    repo_states: dict[str, RepoState],
    plans: list[ReleasePlan],
) -> None:
    failures: list[str] = []
    for repo_name in sorted(required_repos_for_apply(plans)):
        state = repo_states[repo_name]
        check_runs = latest_check_runs_by_name(github_check_runs(repo_name, state.origin_sha))
        if not check_runs:
            failures.append(f"{repo_name}@{state.origin_sha[:12]}: no GitHub check runs found")
            continue
        if not any(c.status == "completed" and c.conclusion == "success" for c in check_runs):
            failures.append(f"{repo_name}: no successful checks")
        for check_run in check_runs:
            if (
                check_run.status != "completed"
                or check_run.conclusion not in GREEN_CHECK_CONCLUSIONS
            ):
                status = f"{check_run.status}/{check_run.conclusion or 'pending'}"
                detail = f"{repo_name}@{state.origin_sha[:12]} {check_run.name}: {status}"
                if check_run.url:
                    detail += f" ({check_run.url})"
                failures.append(detail)
    if failures:
        raise ReleaseError(
            "GitHub checks are not green for the release input refs:\n- " + "\n- ".join(failures)
        )


def print_repo_warnings(repo_states: dict[str, RepoState]) -> None:
    warnings = []
    for repo_name in sorted(repo_states):
        state = repo_states[repo_name]
        problems = []
        if state.branch != "main":
            problems.append(f"branch={state.branch}")
        if not state.clean:
            problems.append("dirty")
        if state.ahead or state.behind:
            problems.append(f"ahead/behind={state.ahead}/{state.behind}")
        if problems:
            warnings.append(f"- {repo_name}: {', '.join(problems)}")
    if warnings:
        print("Repo warnings:")
        for line in warnings:
            print(line)
        print()


def print_plan(plans: list[ReleasePlan]) -> None:
    if not plans:
        print("No releases needed.")
        return

    print("Planned releases:")
    for index, plan in enumerate(plans, start=1):
        previous = plan.latest_version or "none"
        mode_suffix = ""
        if plan.version_mode == "prebumped":
            mode_suffix = " (uses pre-bumped source version)"
        elif plan.version_mode == "initial":
            mode_suffix = " (initial release)"
        elif plan.version_mode.endswith("-prebumped"):
            mode_suffix = " (uses pre-bumped source base)"
        elif plan.version_mode.endswith("-initial"):
            mode_suffix = " (initial prerelease)"
        elif plan.version_mode.endswith("-bump"):
            mode_suffix = " (prerelease bump)"
        version_range = f"[{previous} -> {plan.target_version}]"
        print(f"{index}. {plan.unit.key}: {plan.tag} {version_range}{mode_suffix}")
        print(f"   reason: {plan.reason}")
        if plan.changed_files:
            preview = ", ".join(plan.changed_files[:4])
            if len(plan.changed_files) > 4:
                preview += ", ..."
            print(f"   files: {preview}")


def package_versions(plans: list[ReleasePlan]) -> dict[str, str]:
    """The planned or latest released version of every published package."""
    planned = {plan.unit.key: plan.target_version for plan in plans}
    versions = {}
    for unit in (*UNITS.values(), APPS["xian-vm-wasm"]):
        if not repo_config(unit.repo).path.is_dir():
            continue
        version = planned.get(unit.key) or version_from_tag(unit, latest_tag_for_unit(unit))
        if version is None:
            continue
        if unit.display_name.startswith("xian-tech-"):
            versions[unit.display_name] = _python_version(version)
        versions.update(dict.fromkeys(NPM_PACKAGES.get(unit.key, ()), version))
    return versions


def npm_pins(root: Path) -> dict[str, str]:
    """Exact registry versions of Xian packages. A sibling checkout has none."""
    path = root / "package.json"
    package = read_json(path) if path.is_file() else {}
    pins = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    return {
        name: pin
        for name, pin in pins.items()
        if name.startswith("@xian-tech/") and pin[0].isdigit()
    }


def outdated_npm(root: Path, versions: dict[str, str]) -> dict[str, str]:
    pins = npm_pins(root)
    return {name: versions[name] for name in pins if versions.get(name, pins[name]) != pins[name]}


def unpublished(root: Path, versions: dict[str, str], published) -> list[str]:
    """Packages this repository installs whose release is not live yet."""
    names = sorted({*inputs.required(root, versions), *npm_pins(root)} & versions.keys())
    return [f"{name} {versions[name]}" for name in names if not published(name, versions[name])]


def package_notes(root: Path, versions: dict[str, str]) -> list[str]:
    python = {f"{old} -> {new}" for _, old, new in inputs.outdated(root, versions)}
    npm = {f"{name} -> {version}" for name, version in outdated_npm(root, versions).items()}
    return ["raise: " + ", ".join(sorted(python | npm))] if python or npm else []


def change_notes(unit: ReleaseUnit) -> list[str]:
    tag = latest_tag_for_unit(unit)
    files = relevant_changed_files(unit, tag)
    if not files:
        return []
    workflow = repo_config(unit.repo).path / ".github/workflows/release.yml"
    by_hand = "" if workflow.is_file() else ", released by hand"
    return [f"{len(files)} file(s) changed since {tag}{by_hand}"]


def app_waits(name: str, plans: list[ReleasePlan], versions, published) -> list[str]:
    """Releases that must be live before this app or consumer can follow."""
    # The plan already covers the packages that share a repository with the browser VM.
    root = repo_config(name).path
    waits = [] if name == "xian-vm-wasm" else unpublished(root, versions, published)
    planned = {plan.unit.key: plan.target_version for plan in plans}
    after = APPS[name].after_units if name in APPS else ()
    waits += [f"{key} {planned[key]}" for key in after if key in planned]
    return ["wait for: " + ", ".join(waits)] if waits else []


def app_notes(name: str, plans: list[ReleasePlan], versions, published) -> list[str]:
    """What an app or consumer still needs. Empty when it is up to date."""
    root = repo_config(APPS[name].repo if name in APPS else name).path
    if not root.is_dir():
        return []
    notes = change_notes(APPS[name]) if name in APPS else []
    if name != "xian-vm-wasm":
        notes += package_notes(root, versions)
    return notes + app_waits(name, plans, versions, published) if notes else []


def print_apps(plans: list[ReleasePlan], published=release_apps.published) -> None:
    """List what a coordinated release leaves to the app repositories."""
    versions = package_versions(plans)
    notes = {name: app_notes(name, plans, versions, published) for name in (*APPS, *CONSUMERS)}
    lines = [f"- {name}: " + "\n    ".join(found) for name, found in notes.items() if found]
    if lines:
        print("\nApps and consumers, not tagged by this script:", *lines, sep="\n")


def app_repos() -> list[str]:
    names = [name for name, unit in APPS.items() if unit.repo == name]
    return [name for name in (*names, *CONSUMERS) if repo_config(name).path.is_dir()]


def align_app(name: str, versions: dict[str, str]) -> None:
    """Move an app to released packages. Its own tests decide whether to commit them."""
    repo = repo_config(name)
    ensure_repo_ready(name, get_repo_state(repo))
    inputs.requirements(repo.path, versions)
    if (repo.path / "uv.lock").is_file():
        python = [project for project in versions if not project.startswith("@")]
        refresh = [f"--refresh-package={project}" for project in python]
        run(["uv", "lock", "--python", "3.14", *refresh], cwd=repo.path)
    npm = [f"{package}@{version}" for package, version in outdated_npm(repo.path, versions).items()]
    if npm:
        flags = ["--package-lock-only", "--ignore-scripts", "--prefer-online", "--save-exact"]
        run(["npm", "install", *flags, *npm], cwd=repo.path)
    if not get_repo_state(repo).clean:
        print(f"{name}: updated. Run its tests, then commit.")


def align_apps(names: list[str], published=release_apps.published) -> None:
    versions = package_versions([])
    for name in names or app_repos():
        waits = unpublished(repo_config(name).path, versions, published)
        if waits:
            raise ReleaseError(f"{name}: not published yet: " + ", ".join(waits))
        align_app(name, versions)


def _release_order(plans):
    participating = {p.unit.repo for p in plans}
    if participating.intersection((*inputs.RUNTIME, "xian-stack")):
        participating.update(inputs.RUNTIME)
    order = (
        "xian-contracting",
        "xian-py",
        "xian-js",
        "xian-abci",
        "xian-cli",
        "xian-dex-automation",
        "xian-linter",
        "xian-wallet-browser",
        "xian-stack",
    )
    return [name for name in order if name in participating]


def _sync_native(root, plan):
    name = plan.unit.key
    project = root / "packages" / name
    version = plan.target_version
    changed = _sync_npm(project / "npm", version, {}, {})
    cargo = project / "Cargo.toml"
    record_change(changed, cargo, set_package_version(cargo, version))
    for crate in inputs.RUST_WHEELS:
        lock = root / "packages" / crate / "Cargo.lock"
        if name == crate or name == "xian-compiler-core":
            record_change(changed, lock, update_lock_version(lock, name, version))
    return changed


def _sync_runtime(root, refs, plans):
    changed = inputs.checkout_pins(root, refs)
    for plan in plans.values():
        if plan.unit.repo in ("xian-contracting", "xian-py"):
            changed.update(_package_locks(root, plan.unit.display_name, plan.target_version))
    # Include earlier releases, or a range that one of them missed stays behind.
    changed.update(inputs.requirements(root, package_versions(list(plans.values()))))
    if root.name == "xian-stack":
        changed.update(inputs.wheel_inputs(root, refs["xian-contracting"]))
    return changed


def _sync_repo(root, refs, plans):
    changed = set()
    for plan in plans.values():
        if plan.unit.repo != root.name:
            continue
        if plan.unit.key == "xian-stack":
            changed.update(_sync_stack(root, plans, refs))
        else:
            changed.update(sync_unit_files(plan, plans, root=root))
        if plan.unit.key in inputs.RUST_WHEELS:
            changed.update(_sync_native(root, plan))
    if root.name in (*inputs.RUNTIME, "xian-stack"):
        changed.update(_sync_runtime(root, refs, plans))
    if root.name in ("xian-js", "xian-py", "xian-wallet-browser"):
        changed.update(inputs.component_packages(root, refs))
    return changed


def _check_locks(root):
    if root.name in (*inputs.RUNTIME, "xian-stack") and not (root / "uv.lock").is_file():
        raise ReleaseError(f"{root.name}: missing uv.lock")
    for lock in (root / "uv.lock", *root.glob("packages/*/uv.lock")):
        if lock.is_file():
            run(["uv", "lock", "--check", "--python", "3.14"], cwd=lock.parent)
    if root.name == "xian-contracting":
        for crate in inputs.RUST_WHEELS:
            run(
                ["cargo", "metadata", "--locked", "--format-version", "1", "--all-features"],
                cwd=root / "packages" / crate,
            )


def _sync_all(plans, states, *, scratch=None):
    """Prepare providers first, or replay every edit on clean snapshots to verify."""
    refs = {name: states[name].head_sha for name in required_repos_for_apply(plans)}
    selected = {p.unit.key: p for p in plans}
    for name in _release_order(plans):
        repo = REPOS[name]
        root = scratch / name if scratch else repo.path
        changed = _sync_repo(root, refs, selected)
        if changed and scratch:
            paths = ", ".join(sorted(str(path.relative_to(root)) for path in changed))
            raise ReleaseError(f"{name}: unprepared release inputs ({paths}). Run prepare first.")
        _check_locks(root)
        if changed:
            files = sorted(str(path.relative_to(root)) for path in changed)
            run_git(repo, "add", "--", *files)
            run_git(
                repo,
                "commit",
                "-m",
                "Prepare coordinated release inputs",
                "--",
                *files,
                capture=False,
            )
            refs[name] = run_git(repo, "rev-parse", "HEAD")
            print(f"Review {name}@{refs[name]} before pushing.")


def prepare_plan(plans, states):
    ensure_apply_ready(states, plans)
    _sync_all(plans, states)
    print("Preparation complete. Review, validate and push the local commits before tagging.")


def ensure_workflows_green(name, sha):
    # A successful fast job alone cannot establish that the full workflow ran.
    workflows = ["ci.yml" if name == "xian-dex-automation" else "validate.yml"]
    if name == "xian-contracting":
        workflows.append("determinism.yml")
    for workflow in workflows:
        endpoint = (
            f"repos/{GITHUB_OWNER}/{name}/actions/workflows/{workflow}/runs"
            f"?event=push&branch=main&head_sha={sha}&per_page=1"
        )
        runs = json.loads(run_gh("api", endpoint))["workflow_runs"]
        if not runs or (runs[0]["head_sha"], runs[0]["status"], runs[0].get("conclusion")) != (
            sha,
            "completed",
            "success",
        ):
            raise ReleaseError(f"{name}@{sha[:12]}: {workflow} needs a successful main run")


def verify_plan(plans, states):
    ensure_apply_ready(states, plans)
    required = sorted(required_repos_for_apply(plans))
    with tempfile.TemporaryDirectory(prefix="xian-release-") as directory:
        for name in required:
            target = Path(directory) / name
            run_git(REPOS[name], "checkout-index", "--all", f"--prefix={target}/")
        _sync_all(plans, states, scratch=Path(directory))
    ensure_github_checks_green(states, plans)
    for name in required:
        ensure_workflows_green(name, states[name].head_sha)
    for name in required:
        repo = REPOS[name]
        remote = run_git(repo, "ls-remote", "--exit-code", "origin", "refs/heads/main")
        if get_repo_state(repo) != states[name] or remote.split()[:1] != [states[name].head_sha]:
            raise ReleaseError(f"{name}: release input moved during validation")
    for plan in plans:
        repo = REPOS[plan.unit.repo]
        if tag_exists(repo, plan.tag) or run_git(
            repo, "ls-remote", "origin", f"refs/tags/{plan.tag}"
        ):
            raise ReleaseError(f"{repo.name}: tag {plan.tag} already exists")


def apply_plan(plans: list[ReleasePlan], repo_states: dict[str, RepoState]) -> None:
    verify_plan(plans, repo_states)
    for plan in plans:
        repo = REPOS[plan.unit.repo]
        sha = repo_states[repo.name].head_sha
        run_git(
            repo,
            "tag",
            "-a",
            plan.tag,
            sha,
            "-m",
            f"{plan.unit.display_name} {plan.target_version}",
            capture=False,
        )
        run_git(repo, "push", "origin", f"refs/tags/{plan.tag}", capture=False)


def collect_repo_states(*, fetch: bool) -> dict[str, RepoState]:
    states: dict[str, RepoState] = {}
    for repo in REPOS.values():
        if fetch:
            fetch_repo(repo)
        states[repo.name] = get_repo_state(repo)
    return states


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plan or apply coordinated release tags across the Xian workspace. "
            "The default stable plan also promotes units whose latest tag is a prerelease."
        )
    )
    parser.add_argument(
        "--bump",
        choices=("patch", "minor", "major"),
        default="patch",
        help="Version bump to apply when a repo has not already been pre-bumped on main.",
    )
    parser.add_argument(
        "--prerelease-channel",
        choices=("alpha", "beta", "rc"),
        default=None,
        help="Create prerelease versions on this channel instead of stable releases.",
    )
    parser.add_argument(
        "--beta",
        dest="prerelease_channel",
        action="store_const",
        const="beta",
        help="Shortcut for --prerelease-channel beta.",
    )
    parser.add_argument(
        "--force-all",
        action="store_true",
        help="Plan a release for every non-skipped unit, even when no files changed.",
    )
    parser.add_argument(
        "--skip-unit",
        action="append",
        choices=tuple(sorted(UNITS)),
        default=[],
        help="Release unit to ignore for this run. May be passed more than once.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan_parser = subparsers.add_parser(
        "plan", help="Print the release plan without changing any repo."
    )
    plan_parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Inspect the current local refs without fetching origin first.",
    )

    align_parser = subparsers.add_parser(
        "align", help="Move apps to the released packages without committing."
    )
    align_parser.add_argument(
        "repos", nargs="*", metavar="repo", help="App to move. Default: every app checkout."
    )

    subparsers.add_parser("prepare", help="Create local preparation commits without pushing.")
    subparsers.add_parser(
        "verify", help="Check all final inputs and GitHub results without tagging."
    )
    apply_parser = subparsers.add_parser(
        "apply",
        help="Tag only fully prepared and verified commits.",
    )
    apply_parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Apply using the current local refs without fetching origin first.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    fetch = not getattr(args, "no_fetch", False)
    repo_states = collect_repo_states(fetch=fetch)
    if fetch and args.command in ("plan", "align"):
        with ThreadPoolExecutor() as pool:
            others = [repo_config(name) for name in app_repos() if name not in REPOS]
            list(pool.map(fetch_repo, others))
    if args.command == "align":
        align_apps(args.repos)
        return
    plans = plan_releases(
        repo_states,
        bump=args.bump,
        prerelease_channel=args.prerelease_channel,
        force_all=args.force_all,
        skip_units=set(args.skip_unit),
    )

    if args.command == "plan":
        print_repo_warnings(repo_states)
        print_plan(plans)
        if fetch:
            print_apps(plans)
        return

    if not plans:
        print("No releases needed.")
        return

    if args.command == "prepare":
        prepare_plan(plans, repo_states)
        return
    if args.command == "verify":
        verify_plan(plans, repo_states)
        print("Release inputs verified. No tags created.")
        return
    apply_plan(plans, repo_states)
    print_plan(plans)
    print()
    print("Release tags pushed. GitHub Actions will build and publish the matching releases.")


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, ValueError, OSError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
