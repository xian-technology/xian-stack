"""Synchronize downstream inputs after providers have their final local commits."""

import hashlib
import json
import re
import tomllib
from pathlib import Path

from release_catalog import APPS
from release_rust_inputs import RUST_WHEELS, lock_plan

# Provider order. DEX automation is a qualification input, never a tag target.
RUNTIME = ("xian-contracting", "xian-py", "xian-abci", "xian-cli", "xian-dex-automation")
CHECKOUTS = {
    "xian-abci": {
        "actions/checkout-node-inputs/action.yml": ("xian-contracting", "xian-configs"),
        "workflows/validate.yml": ("xian-py", "xian-js"),
    },
    "xian-cli": {
        "workflows/validate.yml": ("xian-abci", "xian-contracting", "xian-py", "xian-configs"),
    },
    "xian-dex-automation": {"workflows/ci.yml": ("xian-contracting", "xian-py")},
    "xian-stack": {"actions/checkout-localnet/action.yml": ("xian-cli", "xian-dex-automation")},
}

# Rust programs that build the compiler and the VM from source.
NATIVE_LOCKS = {"xian-abci": "native-app/Cargo.lock", "xian-linter": "Cargo.lock"}
CONTRACTING_PIN = re.compile(
    r'(xian-contracting\.git(?:", rev = "|\?rev=))[0-9a-f]{40}(?:(#)[0-9a-f]{40})?'
)


def _package(path: Path) -> dict:
    """The name and version in a package.json, pyproject.toml or Cargo.toml."""
    if path.suffix == ".json":
        return json.loads(path.read_text())
    data = tomllib.loads(path.read_text())
    return data.get("project") or data["package"]


def native_sources(root: Path, refs: dict[str, str]) -> set[Path]:
    """Let a Rust program build the compiler and the VM of this release."""
    lock = root / NATIVE_LOCKS[root.name]
    ref = refs["xian-contracting"]
    changed = set()
    for path in (lock.with_name("Cargo.toml"), lock):
        before = path.read_text()
        text = CONTRACTING_PIN.sub(lambda m: m[1] + ref + (m[2] + ref if m[2] else ""), before)
        for crate in RUST_WHEELS if path == lock else ():
            source = root.parent / "xian-contracting/packages" / crate / "Cargo.toml"
            version = _package(source)["version"]
            pattern = rf'(?m)^(name = "{crate}"\nversion = )"[^"]+"$'
            text, count = re.subn(pattern, rf'\g<1>"{version}"', text)
            if count != 1:
                raise ValueError(f"{path}: expected one {crate}")
        if text != before:
            path.write_text(text)
            changed.add(path)
    return changed


def checkout_pins(root: Path, refs: dict[str, str]) -> set[Path]:
    changed = set()
    for file, providers in CHECKOUTS.get(root.name, {}).items():
        path = root / ".github" / file
        text = path.read_text()
        for repo in providers:
            # Only replace literal pins for the matching checkout and path.
            pattern = (
                r"(?m)^( +)repository: (xian-technology|\$\{\{ github.repository_owner \}\})/"
                + re.escape(repo)
                + r"\n(?:\1ref: [0-9a-f]{40}\n)?(?=\1path: "
                + re.escape(repo)
                + r"$)"
            )
            text, count = re.subn(
                pattern, rf"\g<1>repository: \g<2>/{repo}\n\g<1>ref: {refs[repo]}\n", text
            )
            if count != 1:
                raise ValueError(f"{path}: expected one literal checkout for {repo}")
        if text != path.read_text():
            path.write_text(text)
            changed.add(path)
    return changed


def component_packages(root: Path, refs: dict[str, str]) -> set[Path]:
    """The SDK, linter and wallet workflows read sibling SHAs and versions from JSON."""
    manifest = root / "release-manifest.json"
    data = json.loads(manifest.read_text())
    changed = set()
    for repo, item in data["components"].items():
        if repo not in refs:
            continue
        item["ref"] = refs[repo]
        for name, metadata in item["packages"].items():
            source = root.parent / repo / metadata["path"]
            package = _package(source)
            if package["name"] != name:
                raise ValueError(f"{source} does not provide {name}")
            if name == "@xian-tech/compiler":
                # A coordinated source bump can precede npm publication. Keep the
                # SDK's matching fixture revision until npm has locked the new build.
                lock = json.loads((root / "package-lock.json").read_text())
                if lock["packages"][f"node_modules/{name}"]["version"] != package["version"]:
                    return set()
            metadata["version"] = package["version"]
    if data != json.loads(manifest.read_text()):
        manifest.write_text(json.dumps(data, indent=2) + "\n")
        changed.add(manifest)
    return changed


def wheel_inputs(root: Path, ref: str) -> set[Path]:
    """Create review inputs from tracked locks. Never overwrite an existing set."""
    if not re.fullmatch("[a-f0-9]{40}", ref):
        raise ValueError("invalid contracting revision")
    source = root.parent / "xian-contracting"
    selected = root / "release/rust-inputs" / ref
    metadata = selected / "inputs.json"
    locks = {k: (source / "packages" / k / "Cargo.lock").read_bytes() for k in RUST_WHEELS}
    if selected.exists():
        data = json.loads(metadata.read_text())
        if data["contracting_ref"] != ref or data.get("schema_version") != 2:
            raise ValueError(f"unexpected wheel inputs for {ref}")
        lock_plan(source, selected, data)
        return set()

    selected.mkdir(parents=True)
    data = {
        "schema_version": 2,
        "contracting_ref": ref,
        "sha256": {k: hashlib.sha256(v).hexdigest() for k, v in locks.items()},
        "provenance": {"source": "Compiler and VM Cargo.lock files from the pinned source commit."},
    }
    metadata.write_text(json.dumps(data, indent=2) + "\n")
    for name, content in locks.items():
        (selected / f"{name}.lock").write_bytes(content)
    lock_plan(source, selected, data)
    return {metadata, *(selected / f"{name}.lock" for name in locks)}


def package_files(root: Path) -> list[Path]:
    """Include independently released Python apps nested in a consumer checkout."""
    files = {*root.glob("pyproject.toml"), *root.glob("packages/*/pyproject.toml")}
    for unit in APPS.values():
        if unit.repo == root.name and unit.pypi:
            files.update(root / prefix / "pyproject.toml" for prefix in unit.include_prefixes)
    return sorted(path for path in files if path.is_file())


def _release_numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.match(r"\d+(?:\.\d+)*", version)[0].split("."))


def _raised(extras: str, limits: str, project: str, version: str) -> str:
    """Require the release and keep an upper limit that already admits it."""
    if re.fullmatch(r"==[^,]+", limits):
        return f"{project}{extras}=={version}"
    match = re.fullmatch(r">=[^,]+,<([\d.]+)", limits)
    if match is None:
        raise ValueError(f"unsupported range {project}{extras}{limits}")
    limit, numbers = match[1], _release_numbers(version)
    if numbers >= _release_numbers(limit):
        major, minor = numbers[:2]
        limit = str(major + 1) if major else f"0.{minor + 1}"
    return f"{project}{extras}>={version},<{limit}"


def _ranges(text: str, project: str) -> list[tuple[str, str]]:
    """The extras and limits of each registry requirement. A Git pin has no limits."""
    pattern = rf'"{re.escape(project)}(\[[^]]*\])?([<>=~!][^"]*)"'
    return list(dict.fromkeys(m.groups(default="") for m in re.finditer(pattern, text)))


def required(root: Path, projects) -> set[str]:
    text = "".join(path.read_text() for path in package_files(root))
    return {project for project in projects if _ranges(text, project)}


def moves(text: str, versions: dict[str, str]) -> list[tuple[str, str]]:
    """List each range of a pyproject.toml that must move, as (current, required)."""
    changes = []
    for project, version in versions.items():
        for extras, limits in _ranges(text, project):
            current = f"{project}{extras}{limits}"
            raised = _raised(extras, limits, project, version)
            if current != raised:
                changes.append((current, raised))
    return changes


def outdated(root: Path, versions: dict[str, str]) -> list[tuple[Path, str, str]]:
    """List each range that must move, as (file, current, required). Git pins stay."""
    return [
        (path, *move) for path in package_files(root) for move in moves(path.read_text(), versions)
    ]


def requirements(root: Path, versions: dict[str, str]) -> set[Path]:
    """Move both limits of every Xian range to the given releases."""
    changes = outdated(root, versions)
    for path, current, raised in changes:
        path.write_text(path.read_text().replace(f'"{current}"', f'"{raised}"'))
    return {path for path, _, _ in changes}
