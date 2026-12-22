"""The localnet Make targets drive the localnet scripts."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def dry_run(target, **environment):
    return subprocess.run(
        ["make", "--no-print-directory", "-n", target],
        cwd=ROOT,
        env={**os.environ, **environment},
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_localnet_defaults_use_the_native_backend():
    init = dry_run("localnet-init", LOCALNET_NODES="5", LOCALNET_GENESIS_PROFILE="strict")
    assert "malachite-localnet-init" in init
    assert "--nodes 5" in init
    assert '--genesis-profile "strict"' in init
    assert "malachite-localnet-start" in dry_run("localnet-up")
    assert "malachite-localnet-stop" in dry_run("localnet-down")
    assert "malachite-localnet-status" in dry_run("localnet-status")


def test_validator_image_uses_sibling_sources_and_a_separate_tag():
    build = dry_run("validator-build")
    assert "xian-abci=" in build and "xian-contracting=" in build
    assert "docker/xian-validator.Dockerfile" in build
    assert "xian-validator:local" in build and "xian-node-malachite" not in build
    assert "integrated-malachite" in dry_run("abci-build")
    gate = dry_run("validator-e2e")
    assert "validator_rehearsal.py" in gate and "prepare-matrict-localnet" in gate


def test_graphql_rehearsal_builds_the_image_it_tests():
    recipe = dry_run("graphql-rehearsal", LOCALNET_E2E_NODE_BIN="/qualified/node")
    build, run = recipe.index("docker build"), recipe.index("rehearse-graphql.py")
    assert build < run
    assert recipe.count("xian-postgraphile:rehearsal") == 2
    assert '--malachite-node-bin "/qualified/node"' in recipe[run:]
