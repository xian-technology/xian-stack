"""Empty host path settings fall back to stack defaults, as in stack-env.sh."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "variable, default",
    [
        ("XIAN_CONTRACTS_DIR", "contracts"),
    ],
)
def test_empty_host_paths_resolve_to_stack_defaults(variable, default):
    printed = subprocess.run(
        ["make", "--no-print-directory", "print-env"],
        cwd=ROOT,
        env={**os.environ, variable: ""},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert f"{variable}={ROOT / default}" in printed
