from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]


@pytest.mark.parametrize("setting", ["XIAN_DOCKER_LOG_MAX_FILE_MB", "XIAN_DOCKER_LOG_MAX_FILES"])
@pytest.mark.parametrize("value", ["0", "-1", "1.5", "no"])
def test_invalid_rotation_limits_fail_preflight(setting, value):
    import os
    import subprocess

    result = subprocess.run(
        ["bash", "-c", "source scripts/stack-env.sh; export_stack_env"],
        cwd=ROOT,
        env={**os.environ, setting: value},
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0
    assert f"{setting} must be a positive integer" in result.stderr
