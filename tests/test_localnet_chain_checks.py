from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import localnet_chain_checks as checks
from localnet_accounting_checks import LedgerModel
from localnet_e2e_support import E2EError


def test_accounting_model_conserves_liquid_and_staked_supply_and_rolls_back_failures():
    model = LedgerModel()
    assert model.apply("move", 0, 1, 125)
    assert model.apply("stake", 1, 0, 200)
    assert model.apply("unstake", 1, 0, 50)
    assert model.apply("burn", 0, 0, 25)
    assert model.apply("mint", 0, 2, 10)
    expected = {"balances": [850, 975, 1010, 1000], "staked": [0, 150, 0, 0], "supply": 3985}
    assert model.report() == expected
    assert not model.apply("move", 0, 1, 10000)
    assert not model.apply("unstake", 1, 0, 151)
    assert not model.apply("rollback", 0, 1, 10)
    assert not model.apply("mint", 0, 1, -1)
    assert not model.apply("burn", 0, 1, 0)
    assert model.report() == expected


def test_live_agreement_rejects_result_divergence_even_when_app_hashes_match():
    nodes = [SimpleNamespace(moniker="a"), SimpleNamespace(moniker="b")]
    responses = [{"txs_results": [{"code": 0}]}, {"txs_results": [{"code": 1}]}]
    with (
        patch.object(checks, "height", AsyncMock(return_value=10)),
        patch.object(checks, "wait_height", AsyncMock(return_value=10)),
        patch.object(
            checks,
            "compare_app_hash_window",
            AsyncMock(
                return_value={
                    "ok": True,
                    "checks": [{"height": 10}],
                }
            ),
        ),
        patch.object(checks, "rpc", AsyncMock(side_effect=responses)) as rpc,
    ):
        with pytest.raises(E2EError, match="result/fee/event divergence"):
            asyncio.run(checks.agreement(object(), nodes))
    assert [call.kwargs for call in rpc.await_args_list] == [{"height": 9}, {"height": 9}]


def test_all_lifecycle_phases_are_in_the_regular_e2e_registry():
    from localnet_e2e_phases import phase_names

    assert phase_names()[-10:] == [
        "19-crash-recovery",
        "20-quorum-recovery",
        "21-observer-catchup",
        "23-committed-nonce",
        "24-accounting-invariants",
        "25-block-limits",
        "26-replay-determinism",
        "26-native-app-replay",
        "27-live-pruning",
        "28-protocol-upgrade",
    ]


@pytest.mark.parametrize(
    ("info", "wire_value", "expected"),
    [
        ("str", b"con_factory", "con_factory"),
        ("str", b"unchanged", "unchanged"),
        ("int", b"0", 0),
        ("dict", b'{"value": 1}', {"value": 1}),
        ("str", b"null", "null"),
        (None, b"", None),
    ],
)
def test_live_state_query_accepts_text_and_json_values(info, wire_value, expected):
    import base64

    with patch.object(
        checks,
        "rpc",
        AsyncMock(
            return_value={
                "response": {
                    "code": 0,
                    "info": info,
                    "value": base64.b64encode(wire_value).decode(),
                }
            }
        ),
    ):
        assert asyncio.run(checks.query(object(), object(), "/get/con_child.__owner__")) == expected


def test_sized_probe_respects_the_fee_policy_and_transport_limit():
    import json

    from localnet_execution_checks import admitted_size, sized_probe
    from xian.fee_policy import TxFeePolicy

    policy = TxFeePolicy.from_chain_state(
        {"tx_fee_mode": "paid_metered", "max_tx_chi": 200000, "max_block_chi": 3000000},
        {"min_tx_chi": 250, "bytes_per_chi": 16},
    )
    runner = SimpleNamespace(network={"chain_id": "test"}, seed="limits", run_id="test")
    signer = checks.wallet(runner, "boundary")
    for limit, expected in ((4096, 4096), (4 * 1024 * 1024, 3_200_000)):
        size = admitted_size(limit, policy)
        assert size == expected
        tx = sized_probe(runner, signer, "con_test", size, policy.max_tx_chi)
        assert len(tx.submitted_bytes) == size
        payload = json.loads(tx.json_bytes)["payload"]
        assert payload["nonce"] == 0 and payload["chi_supplied"] == policy.max_tx_chi
        assert policy.minimum_chi(size) <= policy.max_tx_chi


@pytest.mark.parametrize(
    ("indexed", "target"),
    [(None, 0), (False, 0), (1, 0), (0, 7), (6, 7), (9, 7)],
)
def test_retention_rejects_unprotected_outage_or_unverified_catchup(indexed, target):
    policy = {"height": "8", "indexed_height": indexed}
    with (
        patch.object(checks, "query", AsyncMock(return_value=policy)),
        pytest.raises(E2EError, match="retention"),
    ):
        asyncio.run(checks.retention_watermark(None, None, target=target))


@pytest.mark.parametrize(("indexed", "target"), [(0, 0), (7, 7), (8, 7)])
def test_retention_checks_the_outage_transaction_even_as_the_head_advances(indexed, target):
    policy = {"height": "8", "indexed_height": indexed}
    with patch.object(checks, "query", AsyncMock(return_value=policy)) as query:
        assert asyncio.run(checks.retention_watermark("session", "bds", target=target)) == indexed
    query.assert_awaited_once_with("session", "bds", "/retention_policy")


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"mode": "local"},
        {"expected": True},
        {"session_up": True},
        {"last_precommit_height": 1},
        {"last_prevote_height": 1},
    ],
)
def test_observer_cannot_sign_even_if_absent_from_the_active_set(change):
    signing = {
        "mode": "replica",
        "expected": False,
        "session_up": False,
        "last_precommit_height": 0,
        "last_prevote_height": 0,
    }
    status = {"validator_info": None, "signing": signing | change}
    if not change:
        checks.require_observer(status)
        status["validator_info"] = {"address": "active"}
    with pytest.raises(E2EError, match="signing"):
        checks.require_observer(status)


@pytest.mark.parametrize(
    "failure", [None, "pending", "height", "block_hash", "app_hash", "chain_id"]
)
def test_checkpoint_uses_the_clean_donor_after_an_interrupted_decision(tmp_path, failure):
    import json
    from contextlib import nullcontext
    from unittest.mock import Mock

    import localnet_malachite_recovery as recovery

    nodes = [SimpleNamespace(moniker=f"node-{i}") for i in range(5)]
    donor = nodes[-1]
    runner = SimpleNamespace(
        nodes=nodes,
        native=SimpleNamespace(node_bin="node"),
        socket_home=tmp_path,
        start_node_runtime=AsyncMock(),
        stop_node_runtime=AsyncMock(),
        peer_partition=Mock(return_value=nullcontext()),
    )
    checkpoint = {"height": 9, "chain_id": "test", "block_hash": "ab", "app_hash": "cd"}
    first = dict(checkpoint, height=8, pending=True)
    clean = dict(checkpoint, pending=failure == "pending")
    exported = dict(checkpoint, sha256="ef")
    if failure in checkpoint:
        exported[failure] = "changed"
    commands = AsyncMock(side_effect=[json.dumps(x) for x in (first, clean, exported)])
    with patch.object(recovery, "command", commands):
        attempt = recovery.export_checkpoint(runner, "session", tmp_path / "archive")
        if failure:
            with pytest.raises(E2EError, match="checkpoint"):
                asyncio.run(attempt)
        else:
            assert asyncio.run(attempt) == exported
    expected = ["inspect-store", "inspect-store"]
    if failure != "pending":
        expected.append("checkpoint-export")
    assert [call.args[3] for call in commands.await_args_list] == expected
    runner.peer_partition.assert_called_once_with([donor])
    runner.start_node_runtime.assert_any_await("session", donor, target_height=9)
    runner.start_node_runtime.assert_awaited_with("session", donor)
    assert runner.stop_node_runtime.await_count == 2
