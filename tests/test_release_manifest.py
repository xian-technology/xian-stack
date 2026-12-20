from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

from release_manifest import (
    active_manifest_path,
    consensus_engine,
    flatten_outputs,
    load_manifest,
    malachite_candidate,
    validate_manifest,
)

ROOT = Path(__file__).absolute().parents[1]


def test_image_label_pins_exact_release_asset_bytes(tmp_path):
    manifest = tmp_path / "recipe.json"
    manifest.write_bytes((ROOT / "release-manifest.json").read_bytes() + b"\n")
    output = tmp_path / "github-output"
    subprocess.run(
        [
            sys.executable,
            ROOT / "scripts/release_manifest.py",
            "--manifest",
            manifest,
            "github-output",
            "--github-output",
            output,
        ],
        check=True,
    )
    fields = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert fields.get("manifest_sha256") == hashlib.sha256(manifest.read_bytes()).hexdigest()

    workflow = (ROOT / ".github/workflows/release.yml").read_text()
    assert "manifest_sha256: ${{ steps.resolve.outputs.manifest_sha256 }}" in workflow
    label = "io.xian.release.manifest-sha=${{ needs.release-manifest.outputs.manifest_sha256 }}"
    assert label in workflow


@pytest.mark.parametrize("asset_matches", [True, False])
def test_release_diagnostics_verifies_the_exact_recorded_recipe(tmp_path, asset_matches):
    workflow = (ROOT / ".github/workflows/release-diagnostics.yml").read_text()
    check = workflow.split("- name: Check metadata against the immutable source\n", 1)[1]
    script = textwrap.dedent(check.split("python - <<'PY'\n", 1)[1].split("\n          PY", 1)[0])
    source = tmp_path / "xian-stack"
    release = tmp_path / "release-assets"
    source.mkdir()
    release.mkdir()
    recipe = '{"schema_version": 2}\n'
    (source / "release-manifest.json").write_text(recipe)
    (release / "release-manifest.json").write_text(recipe if asset_matches else recipe.strip())
    (release / "image-release.json").write_text(
        '{"version":"1.0.0","images":{"native":{"labels":["org.opencontainers.image.revision=source"]}}}'
    )
    result = subprocess.run(
        [sys.executable, "-"],
        cwd=tmp_path,
        input=script,
        env={"RELEASE_TAG": "v1.0.0", "SOURCE_SHA": "source"},
        text=True,
        capture_output=True,
        check=False,
    )
    if asset_matches:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 1
        assert "release recipe bytes" in result.stderr


class ReleaseManifestTests(unittest.TestCase):
    def test_canonical_recipe_selects_malachite(self) -> None:
        canonical = ROOT / "release-manifest.json"
        self.assertEqual(active_manifest_path(ROOT), canonical)
        self.assertEqual(consensus_engine(load_manifest(canonical)), "malachite")

    def test_repository_manifest_includes_pinned_release_inputs(self) -> None:
        manifest = load_manifest(Path(__file__).absolute().parents[1] / "release-manifest.json")
        validate_manifest(manifest)
        build = manifest["build"]
        self.assertIn("@sha256:", build["python_image"])
        self.assertIn("@sha256:", build["rust_image"])
        self.assertIn("@sha256:", build["uv_image"])
        self.assertRegex(build["debian_snapshot"], r"^[0-9]{8}T[0-9]{6}Z$")
        self.assertRegex(build["source_date_epoch"], r"^[0-9]+$")
        self.assertRegex(build["pip_version"], r"^[0-9][0-9A-Za-z.]+$")
        self.assertRegex(build["packaging_version"], r"^[0-9][0-9A-Za-z.]+$")
        self.assertRegex(build["wheel_version"], r"^[0-9][0-9A-Za-z.]+$")
        self.assertRegex(build["maturin_version"], r"^[0-9][0-9A-Za-z.]+$")
        self.assertRegex(build["malachite_version"], r"^\d+\.\d+\.\d+$")
        self.assertRegex(build["malachite_cargo_lock_sha256"], r"^[0-9a-f]{64}$")

    def test_dockerfile_rust_image_matches_the_manifest_and_minimum_toolchain(self) -> None:
        root = Path(__file__).absolute().parents[1]
        manifest = load_manifest(root / "release-manifest.json")
        dockerfile = (root / "docker" / "xian-node.Dockerfile").read_text()
        default = re.search(r"^ARG RUST_IMAGE=(\S+)$", dockerfile, re.MULTILINE)
        self.assertIsNotNone(default)
        self.assertEqual(default.group(1), manifest["build"]["rust_image"])
        # xian-contracting's native crates declare rust-version 1.98: older
        # toolchains strip macOS libraries that macOS 27 refuses to load.
        version = re.match(r"rust:(\d+)\.(\d+)\.\d+-", manifest["build"]["rust_image"])
        self.assertIsNotNone(version)
        self.assertGreaterEqual((int(version.group(1)), int(version.group(2))), (1, 98))

    def test_flatten_outputs_exports_new_build_fields(self) -> None:
        manifest = load_manifest(Path(__file__).absolute().parents[1] / "release-manifest.json")
        outputs = flatten_outputs(manifest)
        for key in (
            "python_image",
            "rust_image",
            "uv_image",
            "debian_snapshot",
            "source_date_epoch",
            "pip_version",
            "packaging_version",
            "wheel_version",
            "maturin_version",
            "malachite_version",
            "malachite_cargo_lock_sha256",
        ):
            self.assertIn(key, outputs)

    def test_wallet_input_requires_an_immutable_ref_when_present(self) -> None:
        manifest = load_manifest(Path(__file__).absolute().parents[1] / "release-manifest.json")
        self.assertRegex(manifest["components"]["xian-js"]["ref"], r"^[0-9a-f]{40}$")
        manifest["components"]["xian-js"]["ref"] = "main"
        with self.assertRaisesRegex(SystemExit, "xian-js"):
            validate_manifest(manifest)
        del manifest["components"]["xian-js"]
        validate_manifest(manifest)  # Historical release with no wallet phase.

    def test_malachite_release_binds_locked_node_and_selects_native_target(self) -> None:
        manifest = load_manifest(ROOT / "release-manifest.json")
        candidate = malachite_candidate(
            manifest, "b" * 40, "0.1.0", "a" * 64, "xian-native", py_ref="c" * 40
        )
        outputs = flatten_outputs(candidate)
        self.assertEqual(outputs["consensus_engine"], "malachite")
        self.assertEqual(outputs["integrated_target"], "integrated-malachite")
        self.assertEqual(outputs["malachite_cargo_lock_sha256"], "a" * 64)
        self.assertEqual(outputs["xian_abci_ref"], "b" * 40)
        self.assertEqual(outputs["xian_py_ref"], "c" * 40)
        self.assertEqual(manifest["schema_version"], 2)

        with self.assertRaisesRegex(SystemExit, "malachite_cargo_lock_sha256"):
            malachite_candidate(manifest, "b" * 40, "0.1.0", "a" * 63, "xian-native")
        with self.assertRaisesRegex(SystemExit, "xian-abci"):
            malachite_candidate(manifest, "main", "0.1.0", "a" * 64, "xian-native")


if __name__ == "__main__":
    unittest.main()


def test_release_requires_explicit_native_consensus():
    with pytest.raises(SystemExit, match="schema_version"):
        consensus_engine({"schema_version": 1})


@pytest.mark.parametrize(
    "version,consensus",
    [
        (True, {"engine": "malachite"}),
        (2.0, {"engine": "malachite"}),
        (2, {}),
        (2, {"engine": "unknown"}),
        (2, {"engine": "malachite", "other": True}),
    ],
)
def test_release_rejects_ambiguous_consensus(version, consensus):
    with pytest.raises(SystemExit, match="schema_version"):
        consensus_engine({"schema_version": version, "consensus": consensus})


def test_release_has_one_integrated_image():
    recipe = load_manifest(ROOT / "release-manifest.json")
    recipe["images"]["other"] = "unused"
    with pytest.raises(SystemExit, match="images.integrated"):
        validate_manifest(recipe)
