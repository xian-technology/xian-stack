import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from oci_fixture import image_config, write_image

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

import image_release
import verify_release_reproducibility as repro

LABELS = "org.opencontainers.image.title=Xian Node\n\norg.opencontainers.image.version=1.2.3\n"


def record(tmp_path, monkeypatch, digest, *extra):
    output = tmp_path / "image-release.json"
    monkeypatch.setenv("IMAGE_LABELS", LABELS)
    arguments = ["--version", "1.2.3", "--repository", "ghcr.io/x/xian-node", "--digest", digest]
    monkeypatch.setattr(
        sys, "argv", ["image_release.py", *arguments, "--output", str(output), *extra]
    )
    image_release.main()
    return json.loads(output.read_text())


def test_a_rehearsal_records_the_image_from_its_file(tmp_path, monkeypatch):
    archive = tmp_path / "image.tar"
    digest, platforms = write_image(archive)
    assert record(tmp_path, monkeypatch, digest, "--image-archive", str(archive)) == {
        "schema_version": 1,
        "version": "1.2.3",
        "images": {
            "integrated": {
                "repository": "ghcr.io/x/xian-node",
                "version_ref": "ghcr.io/x/xian-node:1.2.3",
                "digest": digest,
                "labels": [
                    "org.opencontainers.image.title=Xian Node",
                    "org.opencontainers.image.version=1.2.3",
                ],
                "platform_digests": platforms,
            }
        },
    }


def test_a_release_records_the_image_from_the_registry(tmp_path, monkeypatch):
    index = {
        "manifests": [
            {"digest": "sha256:a", "platform": {"os": "linux", "architecture": "amd64"}},
            {"digest": "sha256:b", "platform": {"os": "unknown", "architecture": "unknown"}},
        ]
    }
    answer = subprocess.CompletedProcess([], 0, stdout=json.dumps(index))
    with mock.patch.object(repro.subprocess, "run", return_value=answer) as run:
        release = record(tmp_path, monkeypatch, "sha256:c")
    assert run.call_args.args[0][-1] == "ghcr.io/x/xian-node@sha256:c"
    assert release["images"]["integrated"]["platform_digests"] == {"linux/amd64": "sha256:a"}


@pytest.mark.parametrize("same", [True, False])
def test_a_rehearsal_compares_the_rebuilt_image_with_its_file(tmp_path, monkeypatch, same):
    archive = tmp_path / "image.tar"
    digest, platforms = write_image(archive)
    release = record(tmp_path, monkeypatch, digest, "--image-archive", str(archive))
    rebuilt = [(value, image_config(name.split("/")[1])) for name, value in platforms.items()]
    if not same:
        rebuilt[1][1]["rootfs"] = {"type": "layers", "diff_ids": ["sha256:other"]}
    with (
        mock.patch.object(repro, "build_platform_archive"),
        mock.patch.object(repro, "oci_image_config", side_effect=rebuilt),
        mock.patch.object(repro, "remote_image_config", side_effect=AssertionError("registry")),
    ):
        arguments = {
            "manifest": {"images": {"integrated": "xian-node"}},
            "image_release": release,
            "workspace_root": tmp_path,
            "image_archive": archive,
        }
        if same:
            assert set(repro.verify_reproducibility(**arguments)) == {
                "integrated:linux/amd64",
                "integrated:linux/arm64",
            }
        else:
            with pytest.raises(repro.ReproducibilityMismatch, match="linux/arm64.*rootfs"):
                repro.verify_reproducibility(**arguments)
