from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))
import backend
from localnet_e2e_phases import phase_names, required_phase


@pytest.mark.parametrize("suite", ["core", "full"])
def test_paid_five_node_matrict_phase_is_required(suite):
    name = "15-native-xian-matrict"
    assert name in phase_names(suite)
    assert required_phase(name, suite=suite)
    assert "15-shielded-note-token" not in phase_names(suite)
    assert "15-zk-feature-toggle" not in phase_names(suite)


def test_full_suite_can_still_skip_unrelated_optional_phases():
    assert not required_phase("03-intentkit-x402", suite="full")
    assert required_phase("03-intentkit-x402", suite="intentkit-x402")


def test_retired_relayer_cannot_be_started():
    parser = backend.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["start", "--shielded-relayer"])


def test_retired_privacy_cannot_replace_the_required_phase():
    from localnet_e2e_phases import validate_resumed_phases
    from localnet_e2e_support import E2EError

    result = argparse.Namespace(name="15-shielded-note-token", ok=True, details={})
    with pytest.raises(E2EError, match="15-native-xian-matrict"):
        validate_resumed_phases([result], suite="full", start_phase="16-block-ordering")


@pytest.mark.parametrize("suite", ["core", "full"])
def test_run_phase_cannot_report_native_payment_as_skipped(tmp_path, monkeypatch, suite):
    import asyncio
    from unittest.mock import AsyncMock

    from test_localnet_block_ordering_phase import localnet_e2e as e2e

    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(e2e, "collect_failure_diagnostics", AsyncMock(return_value={}))
    runner = e2e.E2ERunner(e2e.build_parser().parse_args(["--suite", suite]))
    with pytest.raises(e2e.E2EError, match="required integration phase"):
        asyncio.run(
            runner.run_phase("15-native-xian-matrict", AsyncMock(return_value={"skipped": True}))
        )
    assert not runner.phase_results[-1].ok


def test_five_validator_commit_needs_four_distinct_votes():
    import base64

    from account_benchmark import commit_vote_size

    signature = base64.b64encode(bytes(3309)).decode()
    votes = [
        {"block_id_flag": 2, "validator_address": str(i), "signature": signature} for i in range(4)
    ]
    assert commit_vote_size(votes, "ml_dsa_65", 5) == 3309
    with pytest.raises(ValueError, match="quorum"):
        commit_vote_size(votes[:3] + votes[:1], "ml_dsa_65", 5)


def test_private_genesis_commits_pool_identity_with_everything_else_held_fixed():
    from localnet_matrict import verify_genesis_pool_commitment
    from xian.state_root import StateRootCache

    pool_id = "a1" * 32
    entries = {"__matrict_pool_id": pool_id, "currency.balances:example": 30}
    root = StateRootCache(entries.items()).root_hash.hex()
    genesis = {
        "app_hash": root,
        "abci_genesis": {"genesis": [{"key": k, "value": v} for k, v in entries.items()]},
    }
    evidence = verify_genesis_pool_commitment(genesis, pool_id)
    assert evidence["app_hash"] == root
    assert evidence["different_pool_app_hash"] != root
    assert entries["__matrict_pool_id"] == pool_id


def test_malachite_private_checkpoint_binds_the_successor_to_the_certified_parent():
    import asyncio
    from unittest.mock import AsyncMock

    from localnet_e2e_support import E2EError
    from localnet_malachite_matrict import malachite_checkpoint_at

    signed = {
        "header": {"height": "70"},
        "commit": {
            "height": "70",
            "block_id": {"hash": "ABCD"},
            "malachite": {"certificate": "dGVzdA=="},
        },
    }
    successor = {"height": "71", "last_block_id": {"hash": "ABCD"}, "app_hash": "0123"}
    rpc = AsyncMock()
    rpc.request.side_effect = lambda method, *_: {
        "commit": {"signed_header": signed, "canonical": True},
        "block": {"block": {"header": successor}},
    }[method]
    assert asyncio.run(malachite_checkpoint_at(rpc, 70, 0)) == ("0123", "ABCD")
    successor["last_block_id"]["hash"] = "WRONG"
    with pytest.raises(E2EError, match="checkpoint and successor disagree"):
        asyncio.run(malachite_checkpoint_at(rpc, 70, 0))
