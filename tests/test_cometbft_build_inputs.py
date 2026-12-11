from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))
import release_manifest

ROOT = Path(__file__).absolute().parents[1]


@pytest.fixture
def upstream_manifest(tmp_path):
    data = release_manifest.load_manifest(ROOT / "release-manifest.cometbft.json")
    for field in ("cometbft_patch_path", "cometbft_patch_sha256", "cometbft_history_revision"):
        data["build"].pop(field, None)
    data["build"].pop("cometbft_abci_flush_patch_sha256", None)
    path = tmp_path / "release-manifest.cometbft.json"
    path.write_text(json.dumps(data))
    return path, data


@pytest.fixture
def patched_manifest():
    import hashlib

    data = release_manifest.load_manifest(ROOT / "release-manifest.cometbft.json")
    patch = ROOT / "docker/cometbft-abci-flush-2ms.patch"
    data["build"]["cometbft_abci_flush_patch_sha256"] = hashlib.sha256(
        patch.read_bytes()
    ).hexdigest()
    return data


@pytest.mark.parametrize(
    "field", ["cometbft_patch_path", "cometbft_patch_sha256", "cometbft_history_revision"]
)
def test_custom_comet_build_inputs_are_rejected(upstream_manifest, field):
    _, data = upstream_manifest
    data["build"][field] = "unreviewed"
    with pytest.raises(SystemExit, match="Unsupported CometBFT"):
        release_manifest.validate_manifest(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("cometbft_source_commit", "short"),
        ("cometbft_source_sha256", "short"),
        ("cometbft_version", "0.39.3"),
        ("cometbft_source_url", "https://example.test/source"),
    ],
)
def test_release_validation_requires_upstream_pins(upstream_manifest, field, value):
    _, data = upstream_manifest
    data["build"][field] = value
    with pytest.raises(SystemExit, match=field):
        release_manifest.validate_manifest(data)


def test_release_exports_only_upstream_inputs(upstream_manifest, tmp_path):
    path, data = upstream_manifest
    output = tmp_path / "outputs"
    release_manifest.command_github_output(SimpleNamespace(manifest=path, github_output=output))
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    for key in ("cometbft_source_commit", "cometbft_source_url", "cometbft_source_sha256"):
        assert values[key] == data["build"][key]
    assert not any("patch" in key or "history" in key for key in values)
    assert (
        release_manifest.cometbft_build_id(data["build"]) == data["build"]["cometbft_source_commit"]
    )


def test_reproducible_build_passes_upstream_pins_only(upstream_manifest, tmp_path, monkeypatch):
    import verify_release_reproducibility as repro

    _, data = upstream_manifest
    observed = []
    monkeypatch.setattr(repro.subprocess, "run", lambda command, **kwargs: observed.append(command))
    images = {"images": {name: {"labels": ["example=label"]} for name in ("integrated", "split")}}
    repro.build_platform_archive(
        manifest=data,
        image_release=images,
        workspace_root=tmp_path,
        target="split",
        platform="linux/arm64",
        archive_path=tmp_path / "image.tar",
    )
    assert len(observed) == 1
    for name in ("cometbft_source_commit", "cometbft_source_url", "cometbft_source_sha256"):
        assert f"{name.upper()}={data['build'][name]}" in observed[0]
    assert "COMETBFT_ABCI_FLUSH_PATCH_SHA256=" in observed[0]
    assert not any("COMETBFT_PATCH" in item or "COMETBFT_HISTORY" in item for item in observed[0])


@pytest.mark.parametrize("bad", [None, [], 3, "manifest"])
def test_manifest_boundary_rejects_nonobjects(bad):
    with pytest.raises(SystemExit, match="object"):
        release_manifest.validate_manifest(bad)


@pytest.mark.parametrize("section", ["components", "build", "images"])
@pytest.mark.parametrize("bad", [None, [], 3, "object"])
def test_manifest_sections_require_objects(upstream_manifest, section, bad):
    _, data = upstream_manifest
    data[section] = bad
    with pytest.raises(SystemExit, match=section):
        release_manifest.validate_manifest(data)


@pytest.mark.parametrize("field", ["repository", "ref"])
@pytest.mark.parametrize("bad", [None, "", 3])
def test_component_coordinates_require_nonempty_strings(upstream_manifest, field, bad):
    _, data = upstream_manifest
    data["components"]["xian-abci"][field] = bad
    with pytest.raises(SystemExit, match=field):
        release_manifest.validate_manifest(data)


def test_manifest_requires_component_record(upstream_manifest):
    _, data = upstream_manifest
    data["components"]["xian-abci"] = None
    with pytest.raises(SystemExit, match="xian-abci"):
        release_manifest.validate_manifest(data)


@pytest.mark.parametrize("section,field", [("build", "go_image"), ("images", "integrated")])
@pytest.mark.parametrize("bad", [None, "", 3])
def test_required_release_values_must_be_strings(upstream_manifest, section, field, bad):
    _, data = upstream_manifest
    data[section][field] = bad
    with pytest.raises(SystemExit, match=section + "." + field):
        release_manifest.validate_manifest(data)


@pytest.mark.parametrize("version", [0, 2, None, "1", True, False])
def test_release_schema_requires_integer_revision_one(upstream_manifest, version):
    _, data = upstream_manifest
    data["schema_version"] = version
    with pytest.raises(SystemExit, match="schema_version"):
        release_manifest.validate_manifest(data)


def test_integrated_image_contains_validator_helper_from_same_comet_source():
    dockerfile = (ROOT / "docker/xian-node.Dockerfile").read_text()
    assert "COPY docker/validator-key /tmp/validator-key" in dockerfile
    assert "-o /out/xian-validator-key /tmp/validator-key/main.go" in dockerfile
    assert "COPY --from=cometbft-builder /out/xian-validator-key /usr/local/bin/" in dockerfile


def test_native_tools_use_the_verified_release_source_and_receipt_helper(tmp_path, monkeypatch):
    import build_comet_tools as builder

    binary_dir = tmp_path / "bin"
    calls = []
    monkeypatch.setattr(builder, "urlretrieve", lambda url, path: path.write_bytes(b"archive"))

    def record(command, *, check, **kwargs):
        calls.append((list(map(str, command)), kwargs))
        if "prepare-cometbft-source.sh" in str(command[0]):
            Path(command[2]).mkdir()

    monkeypatch.setattr(builder.subprocess, "run", record)
    builder.build(binary_dir)
    build = release_manifest.load_manifest(ROOT / "release-manifest.cometbft.json")["build"]
    assert calls[0][1]["env"]["COMETBFT_SOURCE_SHA256"] == build["cometbft_source_sha256"]
    assert calls[1][0][-1] == "./cmd/cometbft"
    assert calls[0][1]["env"]["COMETBFT_ABCI_FLUSH_PATCH_SHA256"] == ""
    assert release_manifest.cometbft_build_id(build) in " ".join(calls[1][0])
    assert calls[-1][0][-1].endswith("docker/validator-key/main.go")
    assert calls[1][1]["cwd"] == calls[-1][1]["cwd"]


def test_current_manifest_and_dockerfile_default_to_stock_cometbft():
    data = release_manifest.load_manifest(ROOT / "release-manifest.cometbft.json")
    build = data["build"]
    dockerfile = (ROOT / "docker/xian-node.Dockerfile").read_text()
    assert "cometbft_abci_flush_patch_sha256" not in build
    assert "ARG COMETBFT_ABCI_FLUSH_PATCH_SHA256=" not in dockerfile
    assert release_manifest.cometbft_build_id(build) == build["cometbft_source_commit"]


def test_historical_manifest_binds_the_reviewed_timer_patch_bytes(patched_manifest):
    release_manifest.validate_manifest(patched_manifest)
    build = patched_manifest["build"]
    digest = build["cometbft_abci_flush_patch_sha256"]
    assert (
        release_manifest.cometbft_build_id(build)
        == build["cometbft_source_commit"] + ".xian." + digest
    )


@pytest.mark.parametrize("value", ["", None, "0" * 64, "abc"])
def test_timer_patch_must_be_the_reviewed_digest(upstream_manifest, value):
    _, data = upstream_manifest
    data["build"]["cometbft_abci_flush_patch_sha256"] = value
    with pytest.raises(SystemExit, match="patch"):
        release_manifest.validate_manifest(data)


def test_timer_patch_requires_exact_base_archive_and_commit(patched_manifest):
    patched_manifest["build"]["cometbft_source_sha256"] = "0" * 64
    with pytest.raises(SystemExit, match="archive"):
        release_manifest.validate_manifest(patched_manifest)


def test_timer_patch_rejects_a_different_source_revision(patched_manifest):
    build = patched_manifest["build"]
    build["cometbft_source_commit"] = "1" * 40
    build["cometbft_source_url"] = (
        "https://codeload.github.com/cometbft/cometbft/tar.gz/" + build["cometbft_source_commit"]
    )
    with pytest.raises(SystemExit, match="archive"):
        release_manifest.validate_manifest(patched_manifest)


def test_stock_manifest_overrides_an_ambient_patch_value(upstream_manifest, tmp_path, monkeypatch):
    import build_comet_tools as builder

    path, data = upstream_manifest
    calls = []
    monkeypatch.setenv("COMETBFT_ABCI_FLUSH_PATCH_SHA256", "unrelated")
    monkeypatch.setattr(
        builder, "urlretrieve", lambda url, archive: archive.write_bytes(b"archive")
    )

    def capture(command, **kwargs):
        calls.append((list(map(str, command)), kwargs))

    monkeypatch.setattr(builder.subprocess, "run", capture)
    builder.build(tmp_path / "tools", manifest_path=path)
    assert calls[0][1]["env"]["COMETBFT_ABCI_FLUSH_PATCH_SHA256"] == ""
    expected = data["build"]["cometbft_source_commit"]
    assert any(arg.endswith("=" + expected) for arg in calls[1][0])
