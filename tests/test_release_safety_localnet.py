import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def _run_release_safety(tmp_path, *arguments, e2e_exit=0):
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    for name in ("make", "docker", "uv"):
        binary = binary_dir / name
        binary.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "if Path(sys.argv[0]).name == 'make':\n"
            "    with open(os.environ['RELEASE_TEST_CALLS'], 'a') as output:\n"
            "        output.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "    if 'localnet-e2e' in sys.argv:\n"
            "        sys.exit(int(os.environ['RELEASE_TEST_EXIT']))\n"
        )
        binary.chmod(0o755)
    calls = tmp_path / "calls.jsonl"
    env = {key: value for key, value in os.environ.items() if not key.startswith("XIAN_")}
    env.update(
        PATH=f"{binary_dir}{os.pathsep}{os.environ['PATH']}",
        GITHUB_ACTIONS="false",
        RELEASE_TEST_CALLS=str(calls),
        RELEASE_TEST_EXIT=str(e2e_exit),
        XIAN_STACK_SECRETS_ENV=str(tmp_path / "secrets.env"),
        XIAN_COMETBFT_HOME=str(tmp_path / "node"),
        XIAN_BDS_DATA_DIR=str(tmp_path / "bds"),
        XIAN_CONTRACTS_DIR=str(tmp_path / "contracts"),
    )
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["bash", str(root / "scripts/release-safety.sh"), *arguments],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    recorded = calls.read_text().splitlines() if calls.exists() else []
    return result, [json.loads(line) for line in recorded]


@pytest.mark.parametrize("e2e_exit", [0, 23])
def test_release_wrapper_requires_full_suite_and_preserves_failure(tmp_path, e2e_exit):
    result, calls = _run_release_safety(
        tmp_path,
        "--skip-repo-validation",
        "--skip-protocol-safety",
        "--skip-vm-report",
        e2e_exit=e2e_exit,
    )
    assert result.returncode == e2e_exit, result.stderr
    assert calls == [
        ["localnet-e2e", "LOCALNET_E2E_ENGINE=cometbft", "LOCALNET_E2E_SUITE=full"],
        ["localnet-down"],
    ]


def test_release_wrapper_rejects_the_removed_validator_governance_alias(tmp_path):
    # --skip-protocol-safety is the one spelling; the old alias is refused.
    result, calls = _run_release_safety(tmp_path, "--skip-validator-governance")
    assert result.returncode == 1
    assert "unknown argument: --skip-validator-governance" in result.stderr
    assert calls == []
