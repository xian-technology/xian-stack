"""Exercise the s6 service entrypoint used in the integrated image."""

import os
import subprocess
from pathlib import Path

import pytest


OVERLAY = Path(__file__).resolve().parents[1] / "docker/s6-overlay"


@pytest.mark.parametrize(
    ("private", "address"),
    [(None, "tcp://0.0.0.0:26657"), ("1", "tcp://127.0.0.1:26657"), ("unexpected", None)],
)
def test_cometbft_runtime_bind(tmp_path, private, address):
    executable = tmp_path / "cometbft"
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    executable.chmod(0o755)
    environment = {**os.environ, "PATH": f"{tmp_path}:{OVERLAY}/usr/local/bin:{os.environ['PATH']}"}
    environment.pop("XIAN_PRIVATE_VALIDATOR_RPC", None)
    if private is not None:
        environment["XIAN_PRIVATE_VALIDATOR_RPC"] = private
    result = subprocess.run(
        ["sh", str(OVERLAY / "etc/xian-services.d/cometbft/run")],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    if address is None:
        assert result.returncode != 0
    else:
        assert result.returncode == 0
        assert result.stdout.splitlines() == ["node", "--rpc.laddr", address]
