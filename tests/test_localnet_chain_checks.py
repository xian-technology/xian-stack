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
from localnet_replay_capture import result_digest
from localnet_sync_checks import set_config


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


@pytest.mark.parametrize(
    "changed",
    [
        {"code": 1},
        {"data": "Yg=="},
        {"gas_used": "2"},
        {"events": [{"type": "transfer", "attributes": [{"key": "amount", "value": "2"}]}]},
    ],
)
def test_replay_oracle_detects_execution_fee_and_event_drift(changed):
    result = {
        "code": 0,
        "data": "YQ==",
        "gas_used": "1",
        "events": [{"type": "transfer", "attributes": [{"key": "amount", "value": "1"}]}],
    }
    assert result_digest([result]) != result_digest([{**result, **changed}])


def test_replay_oracle_normalizes_protobuf_defaults_without_changing_event_order():
    assert result_digest([{}]) == result_digest([{"code": 0, "gas_used": "0", "events": []}])
    assert result_digest([{}]) == result_digest([{"events": None}])
    assert result_digest([{"code": 1}, {"code": 0}]) != result_digest([{"code": 0}, {"code": 1}])


def test_config_edit_is_scoped_and_rejects_a_missing_setting():
    original = "[rpc]\nenable = false\n[p2p]\nenable = false\n"
    assert set_config(original, "p2p", {"enable": True}) == (
        "[rpc]\nenable = false\n[p2p]\nenable = true\n"
    )
    with pytest.raises(E2EError, match="Missing/duplicate"):
        set_config(original, "p2p", {"missing": 2})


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

    assert phase_names()[-7:] == [
        "19-crash-recovery",
        "20-quorum-recovery",
        "21-fresh-node-sync",
        "23-committed-nonce",
        "24-accounting-invariants",
        "25-block-limits",
        "26-replay-determinism",
    ]


@pytest.mark.parametrize("address_reused", [False, True])
@pytest.mark.parametrize("explicit_ip_supported", [False, True])
def test_partition_restores_network_after_workload_failure(address_reused, explicit_ip_supported):
    import json

    import localnet_recovery_checks as recovery

    original = {"IPAddress": "172.30.0.4", "Aliases": ["node-4", "validator"]}
    connected = {"test_localnet": original.copy()}
    calls = []

    async def command(*args):
        calls.append(args)
        if args[:3] == ("docker", "network", "inspect"):
            endpoints = (
                {"restarted-peer": {"IPv4Address": "172.30.0.4/16"}} if address_reused else {}
            )
            return json.dumps([{"Containers": endpoints}])
        if args[:2] == ("docker", "inspect"):
            return json.dumps([{"NetworkSettings": {"Networks": connected}}])
        if args[:3] == ("docker", "network", "connect"):
            if "--ip" in args and not explicit_ip_supported:
                raise E2EError(
                    "user specified IP address is supported only when connecting "
                    "to networks with user configured subnets"
                )
            connected[args[-2]] = {}
        if args[:3] == ("docker", "network", "disconnect"):
            connected.pop(args[-2])
        return ""

    async def exercise():
        runner = SimpleNamespace(run_id="test")
        node = SimpleNamespace(moniker="node-4", cometbft_container="validator-4")
        async with recovery.partition(runner, [node]):
            assert "test_localnet" not in connected
            raise RuntimeError("workload failed")

    with patch.object(recovery, "command", command):
        with pytest.raises(RuntimeError, match="workload failed"):
            asyncio.run(exercise())
    assert list(connected) == ["test_localnet"]
    expected = ("docker", "network", "connect")
    if not address_reused:
        expected += ("--ip", "172.30.0.4")
    expected += ("--alias", "node-4", "--alias", "validator", "test_localnet", "validator-4")
    assert expected in calls
    if not address_reused and not explicit_ip_supported:
        retry = ("docker", "network", "connect") + expected[5:]
        assert calls[calls.index(expected) + 1] == retry
    assert calls[-1] == ("docker", "network", "rm", "xian-e2e-partition-test")


def test_resource_boundary_restores_consensus_timings_after_failure(tmp_path):
    import localnet_execution_checks as execution

    original = (
        '[consensus]\ntimeout_propose = "3s"\ntimeout_prevote = "1s"\ntimeout_precommit = "1s"\n'
    )
    config = tmp_path / "config.toml"
    config.write_text(original)
    runner = SimpleNamespace(nodes=[object()], restart_localnet_and_wait_ready=AsyncMock())

    async def failed_workload(*args):
        assert 'timeout_propose = "30s"' in config.read_text()
        raise RuntimeError("boundary workload failed")

    with (
        patch.object(execution, "config_path", return_value=tmp_path / "xian.toml"),
        patch.object(execution, "limits_workload", failed_workload),
        patch.object(execution, "agreement", AsyncMock()),
        pytest.raises(RuntimeError, match="boundary workload failed"),
    ):
        asyncio.run(execution.limits_phase(runner, object()))
    assert config.read_text() == original
    assert runner.restart_localnet_and_wait_ready.await_count == 2


def test_config_publication_keeps_open_readers_on_a_complete_file(tmp_path):
    path = tmp_path / "config.toml"
    original = '[consensus]\ntimeout_propose = "3s"\n'
    updated = '[consensus]\ntimeout_propose = "30s"\n'
    path.write_text(original)
    path.chmod(0o640)
    with path.open() as reader:
        checks.write_config(path, updated)
        assert reader.read() == original
    assert path.read_text() == updated
    assert path.stat().st_mode & 0o777 == 0o640


def test_observer_readiness_hashes_exclude_mutable_peer_book(tmp_path):
    import json

    config = tmp_path / "config"
    config.mkdir()
    (config / "config.toml").write_text('[rpc]\nladdr = "tcp://0.0.0.0:26657"\n')
    (config / "addrbook.json").write_text('{"peers": []}')
    initial = checks.config_hashes(tmp_path)
    (config / "addrbook.json").write_text('{"peers": ["discovered-peer"]}')
    assert checks.config_hashes(tmp_path) == initial
    assert set(json.loads(initial)) == {"config/config.toml"}


def test_replay_readiness_does_not_read_container_owned_signing_state(tmp_path):
    from localnet_replay_corpus import replay_input_hashes

    (tmp_path / "config").mkdir()
    (tmp_path / "config/config.toml").write_text("[rpc]\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "data/block.db").write_bytes(b"source blocks")
    (tmp_path / "data/priv_validator_state.json").write_text("{}")
    read_bytes = Path.read_bytes

    def protected_read(path):
        if path.name == "priv_validator_state.json":
            raise PermissionError("container-owned mode 0600")
        return read_bytes(path)

    with patch.object(Path, "read_bytes", protected_read):
        assert set(replay_input_hashes(tmp_path)) == {"config/config.toml", "data/block.db"}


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
