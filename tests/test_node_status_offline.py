"""Exercise the actual status entrypoint without a Docker daemon or user node."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[1]


def status(tmp_path, *, rows="[]", exit_code=0, version=""):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(ROOT / "scripts/node-status.sh", scripts / "node-status.sh")
    (scripts / "stack-env.sh").write_text("export_stack_env() { :; }\n")
    docker = tmp_path / "docker"
    docker.write_text("""#!/usr/bin/env python3
import os,sys
if "ps" in sys.argv:
    print(os.environ["FAKE_COMPOSE_ROWS"])
    raise SystemExit(int(os.environ["FAKE_COMPOSE_EXIT"]))
if os.environ["FAKE_COMET_VERSION"]:
    if sys.argv[-3:] == ["/bin/bash", "-lc", "true"]:
        raise SystemExit(0)
    if sys.argv[-3:] == ["abci", "cometbft", "version"]:
        print(os.environ["FAKE_COMET_VERSION"])
        raise SystemExit(0)
raise SystemExit(1)
""")
    docker.chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
        "FAKE_COMPOSE_ROWS": rows,
        "FAKE_COMET_VERSION": version,
        "FAKE_COMPOSE_EXIT": str(exit_code),
    }
    result = subprocess.run(
        ["bash", str(scripts / "node-status.sh")], env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_failed_compose_query_cannot_prove_stopped(tmp_path):
    result = status(tmp_path, exit_code=1)
    assert result["runtime_status_known"] is False
    assert result["backend_running"] is False


def test_successful_empty_runtime_query_is_known(tmp_path):
    result = status(tmp_path)
    assert result["runtime_status_known"] is True
    assert result["compose_services"] == []
    assert result["cometbft_binary_version"] is None


@pytest.mark.parametrize("state", ["running", "paused", "restarting", "exited"])
def test_runtime_status_preserves_every_observed_state(tmp_path, state):
    rows = json.dumps([{"Service": "abci", "State": state}])
    result = status(tmp_path, rows=rows)
    assert result["runtime_status_known"] is True
    assert result["runtime_containers"] == ["abci"]
    assert result["compose_services"][0]["state"] == state
    assert result["runtime_services_running"] is (state == "running")


@pytest.mark.parametrize("version", ["0.39.0", "0.39.0+source.xian.patch"])
def test_status_reads_version_from_the_integrated_service(tmp_path, version):
    assert status(tmp_path, version=version)["cometbft_binary_version"] == version
