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
