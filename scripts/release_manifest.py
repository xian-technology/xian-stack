#!/usr/bin/env python3

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path

REQUIRED_COMPONENTS = (
    "xian-abci",
    "xian-configs",
    "xian-contracting",
    "xian-py",
)
SHARED_BUILD_FIELDS = (
    "python_image",
    "rust_image",
    "uv_image",
    "debian_snapshot",
    "source_date_epoch",
    "pip_version",
    "packaging_version",
    "wheel_version",
    "maturin_version",
)
COMETBFT_BUILD_FIELDS = (
    "go_image",
    "s6_overlay_version",
    "s6_overlay_noarch_sha256",
    "s6_overlay_x86_64_sha256",
    "s6_overlay_aarch64_sha256",
    "cometbft_version",
    "cometbft_source_url",
    "cometbft_source_sha256",
    "cometbft_source_commit",
)
MALACHITE_BUILD_FIELDS = ("malachite_version", "malachite_cargo_lock_sha256")
REQUIRED_IMAGE_FIELDS = ("integrated",)
COMETBFT_FLUSH_PATCH = Path(__file__).resolve().parents[1] / "docker/cometbft-abci-flush-2ms.patch"
COMETBFT_FLUSH_BASE_COMMIT = "0880b4d378f347ab16e54ec677ff50d803f37d62"
COMETBFT_FLUSH_BASE_ARCHIVE = "c421c1461494d4e1e922a334f1899aab2f638e990a465316ed6e2437a8d71a66"


def cometbft_build_id(build: dict) -> str:
    commit = build["cometbft_source_commit"]
    if "cometbft_abci_flush_patch_sha256" in build:
        return f"{commit}.xian.{build['cometbft_abci_flush_patch_sha256']}"
    return commit


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text())


def manifest_object(data: dict, name: str) -> dict:
    value = data.get(name)
    if not isinstance(value, dict):
        raise SystemExit(f"release manifest must contain a {name} object")
    return value


def release_component_names(components: dict) -> tuple[str, ...]:
    # Older recipes exercise the node alone. New network acceptance also needs the wallet.
    return (*REQUIRED_COMPONENTS, "xian-js") if "xian-js" in components else REQUIRED_COMPONENTS


def validate_components(components: dict) -> None:
    for name in release_component_names(components):
        component = components.get(name)
        if not isinstance(component, dict):
            raise SystemExit(f"release manifest missing component: {name}")
        for field in ("repository", "ref"):
            value = component.get(field)
            if not value or not isinstance(value, str):
                raise SystemExit(f"component {name} is missing a {field} value")
        if name == "xian-js" and re.fullmatch(r"[0-9a-f]{40}", component["ref"]) is None:
            raise SystemExit("component xian-js requires a full lowercase commit hash")


def validate_string_fields(values: dict, names: tuple[str, ...], prefix: str) -> None:
    for name in names:
        value = values.get(name)
        if not value or not isinstance(value, str):
            raise SystemExit(f"release manifest is missing {prefix}.{name}")


def validate_manifest(data: dict) -> None:
    if not isinstance(data, dict):
        raise SystemExit("release manifest must be an object")
    engine = consensus_engine(data)
    components = manifest_object(data, "components")
    validate_components(components)
    build = manifest_object(data, "build")
    images = manifest_object(data, "images")
    validate_string_fields(build, SHARED_BUILD_FIELDS, "build")
    validate_string_fields(images, REQUIRED_IMAGE_FIELDS, "images")
    if engine == "malachite":
        validate_malachite_pins(components, build)
        if re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", images["integrated"]) is None:
            raise SystemExit("images.integrated must be a container repository name")
    else:
        validate_string_fields(build, COMETBFT_BUILD_FIELDS, "build")
        validate_cometbft_pins(build)


def consensus_engine(data: dict) -> str:
    version = data.get("schema_version")
    if type(version) is int:
        if version == 1 and "consensus" not in data:
            return "cometbft"
        if version == 2 and data.get("consensus") == {"engine": "malachite"}:
            return "malachite"
    raise SystemExit("release manifest requires schema_version 1 (CometBFT) or 2 (Malachite)")


def validate_immutable_components(components: dict) -> None:
    if set(components) != set(release_component_names(components)):
        raise SystemExit("unexpected release source")
    for name, component in components.items():
        if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", component["repository"]) is None:
            raise SystemExit(f"component {name} requires an owner/repository identifier")
        if re.fullmatch(r"[0-9a-f]{40}", component["ref"]) is None:
            raise SystemExit(f"component {name} requires a full lowercase commit hash")


def validate_malachite_pins(components: dict, build: dict) -> None:
    validate_string_fields(build, MALACHITE_BUILD_FIELDS, "build")
    if set(build) != set(SHARED_BUILD_FIELDS + MALACHITE_BUILD_FIELDS):
        raise SystemExit("unexpected build parameter in Malachite release")
    if any(re.search(r"\s", value) for value in build.values()):
        raise SystemExit("Malachite build parameters must be whitespace-free strings")
    for name in ("python_image", "rust_image", "uv_image"):
        if re.fullmatch(r"[^@\s]+@sha256:[0-9a-f]{64}", build[name]) is None:
            raise SystemExit(f"build.{name} must pin an image digest")
    if re.fullmatch(r"\d+\.\d+\.\d+", build["malachite_version"]) is None:
        raise SystemExit("build.malachite_version must pin a stable node version")
    if re.fullmatch(r"[0-9a-f]{64}", build["malachite_cargo_lock_sha256"]) is None:
        raise SystemExit("build.malachite_cargo_lock_sha256 must be a SHA-256 digest")
    validate_immutable_components(components)


def validate_cometbft_pins(build: dict) -> None:
    for name, digits in (
        ("cometbft_source_commit", 40),
        ("cometbft_source_sha256", 64),
    ):
        if re.fullmatch(r"[0-9a-f]{" + str(digits) + r"}", build[name]) is None:
            raise SystemExit(f"build.{name} must be a full lowercase hexadecimal digest")
    if build["cometbft_version"] != "0.40.0":
        raise SystemExit("build.cometbft_version must identify pinned upstream release 0.40.0")
    expected_url = (
        "https://codeload.github.com/cometbft/cometbft/tar.gz/" + build["cometbft_source_commit"]
    )
    if build["cometbft_source_url"] != expected_url:
        raise SystemExit("build.cometbft_source_url must identify the pinned source commit")
    if any(name.startswith(("cometbft_patch", "cometbft_history")) for name in build):
        raise SystemExit("Unsupported CometBFT history or patch input")
    if "cometbft_abci_flush_patch_sha256" in build:
        expected_digest = hashlib.sha256(COMETBFT_FLUSH_PATCH.read_bytes()).hexdigest()
        if build["cometbft_abci_flush_patch_sha256"] != expected_digest:
            raise SystemExit("Unrecognized build.cometbft_abci_flush_patch_sha256")
        if (
            build["cometbft_source_commit"] != COMETBFT_FLUSH_BASE_COMMIT
            or build["cometbft_source_sha256"] != COMETBFT_FLUSH_BASE_ARCHIVE
        ):
            raise SystemExit("The CometBFT timer patch requires its exact reviewed base archive")


def validated_manifest(path: Path) -> dict:
    data = load_manifest(path)
    validate_manifest(data)
    return data


def active_manifest_path(root: Path) -> Path:
    malachite = root / "release-manifest.malachite.json"
    return malachite if malachite.is_file() else root / "release-manifest.json"


def malachite_source_inputs(abci_dir: Path, ref: str) -> tuple[str, str]:
    cargo = git_bytes(abci_dir, "show", f"{ref}:malachite-node/Cargo.toml")
    lock = git_bytes(abci_dir, "show", f"{ref}:malachite-node/Cargo.lock")
    version = tomllib.loads(cargo.decode("utf-8"))["package"]["version"]
    return version, hashlib.sha256(lock).hexdigest()


def git_bytes(root: Path, *command: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *command])


def flatten_outputs(data: dict) -> dict[str, str]:
    engine = consensus_engine(data)
    outputs = {
        "consensus_engine": engine,
        "integrated_target": "integrated-malachite" if engine == "malachite" else "integrated",
    }
    for name, component in data["components"].items():
        prefix = name.replace("-", "_")
        outputs[f"{prefix}_repository"] = component["repository"]
        outputs[f"{prefix}_ref"] = component["ref"]
    for name, value in data["build"].items():
        outputs[name] = value
    outputs["integrated_image_name"] = data["images"]["integrated"]
    return outputs


def command_validate(args: argparse.Namespace) -> None:
    validated_manifest(args.manifest)


def command_select(_args: argparse.Namespace) -> None:
    print(active_manifest_path(Path.cwd()).name)


def command_github_output(args: argparse.Namespace) -> None:
    data = validated_manifest(args.manifest)
    outputs = flatten_outputs(data)
    with Path(args.github_output).open("a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")


def malachite_candidate(
    base: dict,
    abci_ref: str,
    node_version: str,
    lock_sha256: str,
    image_name: str,
    *,
    py_ref: str | None = None,
) -> dict:
    components = dict(base["components"])
    components["xian-abci"] = {**components["xian-abci"], "ref": abci_ref}
    if py_ref is not None:
        components["xian-py"] = {**components["xian-py"], "ref": py_ref}
    build = {field: base["build"][field] for field in SHARED_BUILD_FIELDS}
    build.update(malachite_version=node_version, malachite_cargo_lock_sha256=lock_sha256)
    candidate = {
        "schema_version": 2,
        "consensus": {"engine": "malachite"},
        "components": components,
        "build": build,
        "images": {"integrated": image_name},
    }
    validate_manifest(candidate)
    return candidate


def command_prepare_malachite(args: argparse.Namespace) -> None:
    ref = git_bytes(args.abci_dir, "rev-parse", "HEAD").decode("ascii").strip()
    version, lock_sha256 = malachite_source_inputs(args.abci_dir, ref)
    py_ref = (
        git_bytes(args.py_dir, "rev-parse", "HEAD").decode("ascii").strip()
        if args.py_dir is not None
        else None
    )
    candidate = malachite_candidate(
        validated_manifest(args.manifest),
        ref,
        version,
        lock_sha256,
        args.image_name,
        py_ref=py_ref,
    )
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(candidate, indent=2) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate and export stack release manifest data.")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("release-manifest.json"),
        help="Path to the release manifest file.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser("validate", help="Validate a release manifest.")
    validate_parser.set_defaults(func=command_validate)

    select = subparsers.add_parser(
        "select", help="Name the active release recipe in this checkout."
    )
    select.set_defaults(func=command_select)

    github_output_parser = subparsers.add_parser(
        "github-output",
        help="Write flattened manifest values to a GitHub Actions output file.",
    )
    github_output_parser.add_argument(
        "--github-output",
        required=True,
        help="Path to the GitHub Actions output file.",
    )
    github_output_parser.set_defaults(func=command_github_output)

    prepare = subparsers.add_parser(
        "prepare-malachite", help="Prepare a release recipe from committed Malachite sources."
    )
    prepare.add_argument("--abci-dir", type=Path, required=True)
    prepare.add_argument("--py-dir", type=Path, help="pin the Xian Python client checkout")
    prepare.add_argument("--image-name", required=True)
    prepare.add_argument("--output", type=Path, required=True)
    prepare.set_defaults(func=command_prepare_malachite)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
