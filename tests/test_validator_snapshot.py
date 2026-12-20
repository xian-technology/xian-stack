"""Check the evidence required before and after replacing a stopped peer."""

import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import validator_snapshot as snapshots
from localnet_e2e_support import E2EError


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    net = Mock(home=tmp_path, image="sha256:local")
    point = dict(height=10, block_id="ab", app_hash="cd", time_nanos=100)
    report = dict(
        height=10, block_hash="ab", app_hash="cd", sha256=hashlib.sha256(b"db").hexdigest()
    )
    replies = {"snapshot-export": report, "snapshot-restore": report, "inspect-app": point}

    def docker(operation, *args, data=None):
        if operation == "cp":
            Path(args[-1]).write_bytes(b"db" if args[-1].endswith("snapshot") else b"proof")
            return
        assert operation == "run" and "none" in args and "--read-only" in args
        if "snapshot-witness" in args:
            assert args[args.index("--snapshot-height") + 1] == "10"
            return
        if "snapshot-export" in args:
            assert data == b"proof"
        if "snapshot-restore" in args:
            assert data == b"db"
            assert args[args.index("--sha256") + 1] == report["sha256"]
        command = next(cmd for cmd in replies if cmd in args)
        return json.dumps(replies[command])

    monkeypatch.setattr(snapshots, "docker", docker)
    return net, point, replies


def test_recovery_requires_independent_checkpoint(recovery):
    net, point, replies = recovery
    assert snapshots.restore_peer(net, 4, point, ("CD", "AB")) == replies["snapshot-export"]
    net.install_replica.assert_called_once_with(4)


@pytest.mark.parametrize("field", ["app_hash", "block_hash", "height", "sha256"])
def test_mismatched_export_leaves_original_peer(recovery, field):
    net, point, replies = recovery
    replies["snapshot-export"][field] = "wrong"
    with pytest.raises(E2EError, match="witnessed"):
        snapshots.restore_peer(net, 4, point, ("CD", "AB"))
    net.install_replica.assert_not_called()


@pytest.mark.parametrize("command", ["snapshot-restore", "inspect-app"])
def test_recovery_requires_both_reports_to_match(recovery, command):
    net, point, replies = recovery
    replies[command] = {}
    with pytest.raises(E2EError, match="reports differ|checkpoint changed"):
        snapshots.restore_peer(net, 4, point, ("CD", "AB"))
