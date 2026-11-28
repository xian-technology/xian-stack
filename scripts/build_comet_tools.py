"""Build host-local consensus and key tools from the stack's verified release archive."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlretrieve

from release_manifest import load_manifest, validate_manifest

ROOT = Path(__file__).resolve().parents[1]


def build(directory):
    manifest = load_manifest(ROOT / "release-manifest.json")
    validate_manifest(manifest)
    settings = manifest["build"]
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xian-comet-") as tmp:
        source = Path(tmp) / "source"
        archive = Path(tmp) / "source.tar.gz"
        urlretrieve(settings["cometbft_source_url"], archive)
        subprocess.run(
            [ROOT / "docker/prepare-cometbft-source.sh", archive, source],
            env=os.environ
            | {k.upper(): v for k, v in settings.items() if k.startswith("cometbft_")},
            check=True,
        )
        flags = "-s -w -buildid= -X github.com/cometbft/cometbft/version.TMGitCommitHash="
        for name, package in (
            ("cometbft", "./cmd/cometbft"),
            ("xian-validator-key", ROOT / "docker/validator-key/main.go"),
        ):
            subprocess.run(
                [
                    "go",
                    "build",
                    "-trimpath",
                    "-buildvcs=false",
                    "-ldflags",
                    flags + settings["cometbft_source_commit"],
                    "-o",
                    directory / name,
                    package,
                ],
                cwd=source,
                check=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".artifacts/comet-bin")
    build(parser.parse_args().output)
