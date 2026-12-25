from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

MODULE_PATH = Path(__file__).absolute().parents[1] / "scripts" / "localnet-workload.py"
sys.path.insert(0, str(MODULE_PATH.parent))

if "localnet_workload" in sys.modules:
    localnet_workload = sys.modules["localnet_workload"]
else:
    SPEC = importlib.util.spec_from_file_location("localnet_workload", MODULE_PATH)
    if SPEC is None or SPEC.loader is None:
        raise RuntimeError(f"unable to load {MODULE_PATH}")
    localnet_workload = importlib.util.module_from_spec(SPEC)
    sys.modules[SPEC.name] = localnet_workload
    SPEC.loader.exec_module(localnet_workload)


def _network() -> dict:
    founder = localnet_workload.Wallet()
    nodes = []
    for index in range(3):
        nodes.append(
            {
                "moniker": f"node-{index}",
                "host_rpc_port": 27657 + index * 100,
                "host_p2p_port": 27656 + index * 100,
                "bds_enabled": index == 0,
            }
        )
    return {
        "chain_id": "test-chain",
        "founder_key": founder.private_key,
        "nodes": nodes,
    }


@pytest.mark.parametrize(
    ("start_height", "end_height", "expected_seconds", "expected_basis", "first_block_tps"),
    [
        (1, 3, 4.0, "chain_time", 3.0),
        (1, 2, 2.0, "chain_time", 3.0),
        (0, 1, 9.0, "elapsed_time", None),
    ],
)
def test_committed_window_includes_the_first_blocks_interval(
    monkeypatch, start_height, end_height, expected_seconds, expected_basis, first_block_tps
):
    session = object()
    node = SimpleNamespace(rpc_url="http://127.0.0.1:26657")
    context = SimpleNamespace(session=session, healthy_read_node=AsyncMock(return_value=node))

    async def get_block(rpc_url, height, *, session):
        assert rpc_url == node.rpc_url and session is context.session
        seconds = 2 * height
        timestamp = (
            f"2026-11-22T02:00:{seconds:02d}.123456789+02:00"
            if height == start_height
            else f"2026-11-22T00:00:{seconds:02d}.123456789Z"
        )
        return {
            "result": {
                "block": {
                    "header": {"time": timestamp},
                    "data": {"txs": ["tx"] * 6},
                }
            }
        }

    monkeypatch.setattr(localnet_workload.tr, "get_block_async", get_block)
    block_count = end_height - start_height
    result = asyncio.run(
        localnet_workload.summarize_committed_window_for_range(
            context,
            start_height=start_height,
            end_height=end_height,
            workload_transactions=4 * block_count,
            fallback_elapsed_seconds=9.0,
        )
    )

    assert result["window_seconds"] == expected_seconds
    assert result["window_basis"] == expected_basis
    assert result["chain_transactions"] == 6 * block_count
    assert result["committed_chain_tps"] == round(6 * block_count / expected_seconds, 3)
    assert result["committed_workload_tps"] == round(4 * block_count / expected_seconds, 3)
    assert [block["height"] for block in result["blocks"]] == list(
        range(start_height + 1, end_height + 1)
    )
    assert result["blocks"][0]["instant_tps"] == first_block_tps


def test_automatic_throughput_uses_persistent_sdk_nonce_and_simulation(monkeypatch):
    context = localnet_workload.WorkloadContext(
        _network(), sample_nodes=3, submit_node_index=0, round_robin_submission=False
    )
    context._session = object()
    context.next_nonce = AsyncMock(side_effect=AssertionError("manual nonce allocation"))
    sdk = SimpleNamespace(
        send_tx=AsyncMock(
            return_value=SimpleNamespace(nonce=7, tx_hash="sdk-hash", chi_supplied=125)
        )
    )
    factory = Mock(return_value=sdk)
    monkeypatch.setattr(localnet_workload, "XianAsync", factory)
    wallet = localnet_workload.Wallet()

    async def submit():
        for _ in range(2):
            record = await context.broadcast_tx(
                label="automatic",
                wallet=wallet,
                rpc_index=0,
                contract="currency",
                function="transfer",
                kwargs={},
                expected_success=True,
                automatic=True,
            )
            assert record.nonce == 7
            assert record.tx_hash == "sdk-hash"

    asyncio.run(submit())
    assert factory.call_count == 1
    assert sdk.send_tx.await_count == 2
    for call in sdk.send_tx.await_args_list:
        assert call.kwargs["nonce"] is None
        assert call.kwargs["chi"] is None


def test_manual_throughput_does_not_simulate(monkeypatch):
    context = localnet_workload.WorkloadContext(
        _network(), sample_nodes=3, submit_node_index=0, round_robin_submission=False
    )
    context._session = object()
    context.sticky_submission_index = AsyncMock(return_value=0)
    context.next_nonce = AsyncMock(side_effect=AssertionError("nonce must be explicit"))
    simulate = AsyncMock(side_effect=AssertionError("manual path simulated"))
    monkeypatch.setattr(localnet_workload, "simulated_chi_supply", simulate)
    sdk = SimpleNamespace(send_tx=AsyncMock(return_value=SimpleNamespace(tx_hash="manual-hash")))
    context.client = lambda *_: sdk
    record = asyncio.run(
        context.broadcast_tx(
            label="manual",
            wallet=localnet_workload.Wallet(),
            rpc_index=0,
            contract="currency",
            function="transfer",
            kwargs={},
            expected_success=True,
            nonce=9,
            chi=500,
        )
    )
    assert record.nonce == 9
    assert sdk.send_tx.await_args.kwargs["chi"] == 500
    simulate.assert_not_awaited()


def test_healthy_submission_index_skips_bds_node_when_available() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        port = int(url.rsplit(":", 1)[1].split("/", 1)[0])
        heights = {
            27657: 100,
            27757: 99,
            27857: 100,
        }
        return {
            "result": {
                "sync_info": {
                    "latest_block_height": str(heights[port]),
                    "catching_up": False,
                }
            }
        }

    with patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json):
        selected = asyncio.run(context.healthy_submission_index(0))

    assert selected == 2


def test_healthy_submission_index_does_not_probe_bds_abci() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    status_ports = []
    abci_ports = []

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        port = int(url.rsplit(":", 1)[1].split("/", 1)[0])
        status_ports.append(port)
        return {
            "result": {
                "sync_info": {
                    "latest_block_height": "100",
                    "catching_up": False,
                }
            }
        }

    async def fake_abci_query_responsive(_session, url: str, *, timeout: float = 2.0):
        port = int(url.rsplit(":", 1)[1])
        abci_ports.append(port)
        return True

    with (
        patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json),
        patch.object(
            localnet_workload,
            "abci_query_responsive",
            side_effect=fake_abci_query_responsive,
        ),
    ):
        selected = asyncio.run(context.healthy_submission_index(0))

    assert selected == 1
    assert status_ports == [27757, 27857]
    assert abci_ports == [27757, 27857]


def test_healthy_submission_index_uses_highest_non_bds_when_preferred_lags() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=1,
        round_robin_submission=True,
    )
    context._session = object()

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        port = int(url.rsplit(":", 1)[1].split("/", 1)[0])
        heights = {
            27657: 120,
            27757: 40,
            27857: 118,
        }
        return {
            "result": {
                "sync_info": {
                    "latest_block_height": str(heights[port]),
                    "catching_up": False,
                }
            }
        }

    with patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json):
        selected = asyncio.run(context.healthy_submission_index(1))

    assert selected == 2


def test_healthy_submission_index_skips_abci_unresponsive_node() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=1,
        round_robin_submission=True,
    )
    context._session = object()

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        return {
            "result": {
                "sync_info": {
                    "latest_block_height": "100",
                    "catching_up": False,
                }
            }
        }

    async def fake_abci_query_responsive(_session, url: str, *, timeout: float = 2.0):
        port = int(url.rsplit(":", 1)[1])
        return port != 27757

    with (
        patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json),
        patch.object(
            localnet_workload,
            "abci_query_responsive",
            side_effect=fake_abci_query_responsive,
        ),
    ):
        selected = asyncio.run(context.healthy_submission_index(1))

    assert selected == 2


def test_healthy_state_sample_nodes_skip_lagging_nodes() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        port = int(url.rsplit(":", 1)[1].split("/", 1)[0])
        heights = {
            27657: 120,
            27757: 90,
            27857: 120,
        }
        return {
            "result": {
                "sync_info": {
                    "latest_block_height": str(heights[port]),
                    "catching_up": False,
                }
            }
        }

    with patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json):
        nodes, skipped = asyncio.run(context.healthy_state_sample_nodes())

    assert [node.moniker for node in nodes] == ["node-0", "node-2"]
    assert skipped == ["node-1: height=90, catching_up=False, target=120"]


def test_healthy_read_nodes_prefer_non_bds_samples() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        port = int(url.rsplit(":", 1)[1].split("/", 1)[0])
        heights = {
            27657: 120,
            27757: 90,
            27857: 120,
        }
        return {
            "result": {
                "sync_info": {
                    "latest_block_height": str(heights[port]),
                    "catching_up": False,
                }
            }
        }

    with patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json):
        nodes = asyncio.run(context.healthy_read_nodes())

    assert [node.moniker for node in nodes] == ["node-2"]


def test_get_state_from_healthy_node_fails_over_after_read_timeout() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_read_nodes = AsyncMock(return_value=[context.nodes[1], context.nodes[2]])
    reads = []

    class FakeClient:
        def __init__(self, node_index: int):
            self.node_index = node_index

        async def get_state(self, contract, variable, *keys):
            reads.append((self.node_index, contract, variable, keys))
            if self.node_index == 1:
                raise localnet_workload.TransportError("read timeout")
            return "pair-17"

    context.client = lambda _wallet, node_index: FakeClient(node_index)

    value = asyncio.run(
        context.get_state_from_healthy_node(
            localnet_workload.Wallet(),
            "con_pairs",
            "toks_to_pair",
            "token_a",
            "token_b",
        )
    )

    assert value == "pair-17"
    assert reads == [
        (1, "con_pairs", "toks_to_pair", ("token_a", "token_b")),
        (1, "con_pairs", "toks_to_pair", ("token_a", "token_b")),
        (2, "con_pairs", "toks_to_pair", ("token_a", "token_b")),
    ]


def test_compared_state_value_uses_returned_sample_nodes() -> None:
    state = {
        "ok": True,
        "sample_nodes": ["node-2"],
        "skipped_nodes": ["node-0: height=99, catching_up=False, target=100"],
        "queries": [
            {
                "label": "counter value",
                "values": {"node-2": "17"},
                "errors": {},
            }
        ],
    }

    localnet_workload.require_matching_state("counter_basic", state)
    assert localnet_workload.compared_state_value(state, 0, scenario="counter_basic") == "17"


def test_require_matching_state_reports_mismatched_samples() -> None:
    state = {
        "ok": False,
        "sample_nodes": ["node-0", "node-1"],
        "skipped_nodes": [],
        "queries": [
            {
                "label": "counter value",
                "values": {"node-0": "1", "node-1": "2"},
                "errors": {},
            }
        ],
    }

    try:
        localnet_workload.require_matching_state("counter_basic", state)
    except localnet_workload.WorkloadError as exc:
        assert "counter_basic: state comparison failed" in str(exc)
        assert "node-1" in str(exc)
    else:
        raise AssertionError("expected WorkloadError")


def test_compare_state_retries_until_sampled_nodes_match() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_state_sample_nodes = AsyncMock(
        return_value=([context.nodes[0], context.nodes[1]], [])
    )
    reads = []

    class FakeXianAsync:
        def __init__(self, *, node_url, chain_id, wallet, session, config):
            assert config.vm_profile == "xian_vm_v2"
            self.node_url = node_url

        async def get_state(self, contract, variable, *keys):
            port = int(self.node_url.rsplit(":", 1)[1])
            round_index = min(len(reads) // 2, 1)
            reads.append((round_index, port, contract, variable, keys))
            return {
                0: {27657: "old", 27757: "new"},
                1: {27657: "new", 27757: "new"},
            }[round_index][port]

    with (
        patch.object(localnet_workload, "XianAsync", FakeXianAsync),
        patch.object(localnet_workload.asyncio, "sleep", new=AsyncMock()),
    ):
        state = asyncio.run(
            context.compare_state(
                [
                    {
                        "label": "eventual value",
                        "contract": "con_probe",
                        "variable": "values",
                        "keys": ["latest"],
                    }
                ],
                timeout_seconds=5.0,
                poll_interval_seconds=0.01,
            )
        )

    assert state["ok"] is True
    assert state["queries"][0]["values"] == {"node-0": "new", "node-1": "new"}
    assert len(reads) == 4
    assert context.healthy_state_sample_nodes.await_count == 2


def test_broadcast_tx_retries_transport_timeout_on_next_healthy_node() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=1,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_submission_index = AsyncMock(side_effect=[1, 2])
    sends = []

    class FakeClient:
        def __init__(self, node_index: int):
            self.node_index = node_index

        async def send_tx(self, **kwargs):
            sends.append((self.node_index, kwargs))
            if self.node_index == 1:
                raise localnet_workload.TransportError("node timed out")
            return SimpleNamespace(
                submitted=True,
                admission="accepted",
                message=None,
                tx_hash="tx-hash",
            )

    context.client = lambda _wallet, node_index: FakeClient(node_index)
    wallet = localnet_workload.Wallet()

    record = asyncio.run(
        context.broadcast_tx(
            label="retrying broadcast",
            wallet=wallet,
            rpc_index=1,
            contract="currency",
            function="transfer",
            kwargs={"amount": "1", "to": wallet.public_key},
            chi=1_500,
            expected_success=True,
            nonce=7,
        )
    )

    assert record.tx_hash == "tx-hash"
    assert record.rpc_url == context.nodes[2].rpc_url
    assert [(node_index, kwargs["nonce"]) for node_index, kwargs in sends] == [
        (1, 7),
        (2, 7),
    ]


@pytest.mark.parametrize("expected_success", [True, False])
@pytest.mark.parametrize("supplied,expected", [(None, 125), (20, 20)])
def test_broadcast_preserves_explicit_chi_and_adds_headroom_only_to_estimates(
    supplied, expected, expected_success
):
    context = localnet_workload.WorkloadContext(
        _network(), sample_nodes=3, submit_node_index=0, round_robin_submission=True
    )
    context._session = object()
    context.healthy_submission_index = AsyncMock(return_value=0)
    context.next_nonce = AsyncMock(return_value=7)
    client = SimpleNamespace(
        send_tx=AsyncMock(
            return_value=SimpleNamespace(
                submitted=True, admission="accepted", message=None, tx_hash="tx-hash"
            )
        )
    )
    context.client = lambda *_args: client
    wallet = localnet_workload.Wallet()
    estimate = AsyncMock(return_value=123)
    with patch.object(localnet_workload, "simulated_chi_supply", estimate):
        asyncio.run(
            context.broadcast_tx(
                label="chi policy",
                wallet=wallet,
                rpc_index=0,
                contract="currency",
                function="approve",
                kwargs={"amount": 0, "to": wallet.public_key},
                chi=supplied,
                extra_chi=2,
                expected_success=expected_success,
            )
        )
    assert client.send_tx.await_args.kwargs["chi"] == expected
    assert estimate.await_count == (1 if supplied is None else 0)
    if supplied is None:
        assert estimate.await_args.kwargs == {"must_succeed": expected_success}


@pytest.mark.parametrize("explicit", [True, False])
def test_broadcast_tx_reuses_sticky_node_for_every_nonce_stream(explicit) -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_submission_index = AsyncMock(side_effect=[2, 1, 2, 1])
    context.next_nonce = AsyncMock(side_effect=[4, 5])
    sends = []

    class FakeClient:
        def __init__(self, node_index: int):
            self.node_index = node_index

        async def send_tx(self, **kwargs):
            sends.append((self.node_index, kwargs["nonce"]))
            return SimpleNamespace(
                submitted=True,
                admission="accepted",
                message=None,
                tx_hash=f"tx-hash-{kwargs['nonce']}",
            )

    context.client = lambda _wallet, node_index: FakeClient(node_index)
    wallet = localnet_workload.Wallet()

    first = asyncio.run(
        context.broadcast_tx(
            label="stream nonce 4",
            wallet=wallet,
            rpc_index=0,
            contract="currency",
            function="transfer",
            kwargs={"amount": "1", "to": wallet.public_key},
            chi=1_500,
            expected_success=True,
            nonce=4 if explicit else None,
        )
    )
    second = asyncio.run(
        context.broadcast_tx(
            label="stream nonce 5",
            wallet=wallet,
            rpc_index=0,
            contract="currency",
            function="transfer",
            kwargs={"amount": "1", "to": wallet.public_key},
            chi=1_500,
            expected_success=True,
            nonce=5 if explicit else None,
        )
    )

    assert first.rpc_url == context.nodes[2].rpc_url
    assert second.rpc_url == context.nodes[2].rpc_url
    assert sends == [(2, 4), (2, 5)]
    assert context.healthy_submission_index.await_count == 1


def test_reserve_nonces_uses_highest_nonce_from_healthy_nodes() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_submission_indices = AsyncMock(return_value=[1, 2])
    wallet = localnet_workload.Wallet()

    async def fake_get_nonce(url: str, _address: str, *, session):
        port = int(url.rsplit(":", 1)[1])
        return {
            27757: 41,
            27857: 43,
        }[port]

    with patch.object(localnet_workload.tr, "get_nonce_async", side_effect=fake_get_nonce):
        nonces = asyncio.run(context.reserve_nonces(wallet, 0, count=3))

    assert nonces == [43, 44, 45]


def test_resolve_record_rebroadcasts_signed_tx_after_receipt_timeout() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_submission_index = AsyncMock(return_value=1)
    record = localnet_workload.BroadcastRecord(
        label="recover missing tx",
        contract="currency",
        function="transfer",
        rpc_url=context.nodes[2].rpc_url,
        sender="sender",
        nonce=1,
        expected_success=True,
        expected_message=None,
        response=SimpleNamespace(submitted=True, admission="accepted", message=None),
        tx={"signed": "payload"},
        tx_hash="tx-hash",
    )
    receipt = {
        "height": 12,
        "tx_index": 0,
        "success": True,
        "result": None,
        "events": [],
        "chi_used": 20,
    }
    wait_for_receipt = AsyncMock(
        side_effect=[
            localnet_workload.WorkloadError("missing before rebroadcast"),
            receipt,
        ]
    )
    rebroadcast = AsyncMock(return_value={"result": {"code": 0, "hash": "tx-hash"}})

    with (
        patch.object(localnet_workload, "wait_for_tx_receipt", wait_for_receipt),
        patch.object(localnet_workload.tr, "broadcast_tx_wait_async", rebroadcast),
    ):
        asyncio.run(context._resolve_record(record, timeout_seconds=1.0))

    assert record.height == 12
    assert record.final_success is True
    rebroadcast.assert_awaited_once_with(
        context.nodes[1].rpc_url,
        {"signed": "payload"},
        session=context.session,
    )


def test_resolve_record_waits_for_rebroadcast_response_hash() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    context.healthy_submission_index = AsyncMock(return_value=1)
    record = localnet_workload.BroadcastRecord(
        label="recover missing tx",
        contract="currency",
        function="transfer",
        rpc_url=context.nodes[2].rpc_url,
        sender="sender",
        nonce=1,
        expected_success=True,
        expected_message=None,
        response=SimpleNamespace(submitted=True, admission="accepted", message=None),
        tx={"signed": "payload"},
        tx_hash="initial-hash",
    )
    receipt = {
        "height": 12,
        "tx_index": 0,
        "success": True,
        "result": None,
        "events": [],
        "chi_used": 20,
    }
    wait_for_receipt = AsyncMock(
        side_effect=[
            localnet_workload.WorkloadError("missing before rebroadcast"),
            receipt,
        ]
    )
    rebroadcast = AsyncMock(return_value={"result": {"code": 0, "hash": "rebroadcast-hash"}})

    with (
        patch.object(localnet_workload, "wait_for_tx_receipt", wait_for_receipt),
        patch.object(localnet_workload.tr, "broadcast_tx_wait_async", rebroadcast),
    ):
        asyncio.run(context._resolve_record(record, timeout_seconds=1.0))

    assert record.tx_hash == "REBROADCAST-HASH"
    assert [call.kwargs["tx_hash"] for call in wait_for_receipt.await_args_list] == [
        "initial-hash",
        "REBROADCAST-HASH",
    ]


def test_broadcast_and_confirm_uses_configured_receipt_timeout() -> None:
    record = localnet_workload.BroadcastRecord(
        label="confirmed tx",
        contract="currency",
        function="transfer",
        rpc_url="http://node",
        sender="sender",
        nonce=1,
        expected_success=True,
        expected_message=None,
        response=SimpleNamespace(submitted=True, admission="accepted", message=None),
        tx_hash="tx-hash",
        final_success=True,
    )
    context = SimpleNamespace(
        broadcast_tx=AsyncMock(return_value=record),
        resolve_records=AsyncMock(),
    )

    result = asyncio.run(
        localnet_workload.broadcast_and_confirm(
            context,
            label="confirmed tx",
            wallet=object(),
            rpc_index=0,
            contract="currency",
            function="transfer",
            kwargs={"amount": "1", "to": "receiver"},
            chi=1_500,
            expected_success=True,
            timeout_seconds=123.0,
        )
    )

    assert result is record
    context.resolve_records.assert_awaited_once_with(
        [record],
        timeout_seconds=123.0,
    )


def test_run_scenario_passes_receipt_timeout_to_dex_mixed() -> None:
    args = SimpleNamespace(
        scenario="dex_mixed",
        seed="seed",
        dex_rounds=8,
        receipt_resolution="concurrent",
        receipt_workers=24,
        receipt_timeout_seconds=180.0,
    )
    run_dex_mixed = AsyncMock(return_value={"scenario": "dex_mixed"})
    context = object()

    with patch.object(localnet_workload, "run_dex_mixed", run_dex_mixed):
        result = asyncio.run(localnet_workload.run_scenario(args, context))

    assert result == {"scenario": "dex_mixed"}
    run_dex_mixed.assert_awaited_once_with(
        context,
        seed="seed",
        rounds=8,
        receipt_resolution="concurrent",
        receipt_workers=24,
        receipt_timeout_seconds=180.0,
    )


def test_dex_mixed_waits_for_final_state_to_reach_the_sampled_validators(monkeypatch):
    pairs_contract = ""
    events_by_call = {
        "addLiquidity": ("PairCreated", "Mint"),
        "swapExactTokenForToken": ("Swap",),
        "removeLiquidity": ("Burn",),
    }

    async def broadcast(*, label, function, kwargs, expected_success, **_):
        nonlocal pairs_contract
        if function == "submit_contract" and kwargs["name"].startswith("con_pairs_"):
            pairs_contract = kwargs["name"]
        return SimpleNamespace(
            label=label,
            expected_success=expected_success,
            final_success=expected_success,
            final_message=None,
            events=[
                {"contract": pairs_contract, "event": name}
                for name in events_by_call.get(function, ())
                if expected_success
            ],
        )

    settled = {"ok": True, "queries": [{"values": {"node-0": 1, "node-1": 1}}] * 5}
    context = SimpleNamespace(
        founder_wallet=SimpleNamespace(public_key="founder"),
        nodes=[object()] * 5,
        broadcast_tx=broadcast,
        resolve_records=AsyncMock(),
        contract_submission_kwargs=dict,
        get_state_from_healthy_node=AsyncMock(return_value=1),
        _compare_state_once=AsyncMock(side_effect=[{"ok": False}, settled]),
    )
    context.compare_state = localnet_workload.WorkloadContext.compare_state.__get__(context)
    monkeypatch.setattr(localnet_workload.asyncio, "sleep", AsyncMock())

    result = asyncio.run(
        localnet_workload.run_dex_mixed(
            context,
            seed="delayed-follower",
            rounds=1,
            receipt_resolution="serial",
            receipt_workers=1,
            receipt_timeout_seconds=5.0,
        )
    )

    assert result["state"] == settled
    assert context._compare_state_once.await_count == 2


def test_wait_for_tx_receipt_scans_wide_recent_blocks_after_timeout() -> None:
    session = object()
    scan_args = {}

    class Client:
        node_url = "http://node-1"

        async def wait_for_tx(self, *_args, **_kwargs):
            raise TimeoutError("not indexed")

        def _normalize_tx_lookup(self, lookup):
            return SimpleNamespace(
                raw=lookup,
                execution={"events": [{"event": "Transfer"}], "chi_used": 11},
                success=True,
                message=None,
            )

    client = Client()
    client.session = session

    async def fake_status(_node_url: str, *, session):
        return {"result": {"sync_info": {"latest_block_height": "1500"}}}

    async def fake_lookup(node_url: str, tx_hash: str, **kwargs):
        scan_args.update({"node_url": node_url, "tx_hash": tx_hash, **kwargs})
        return {"result": {"height": "1200", "index": "3"}}

    with (
        patch.object(localnet_workload.tr, "get_status_async", side_effect=fake_status),
        patch.object(
            localnet_workload.tr,
            "_lookup_tx_in_recent_blocks_async",
            side_effect=fake_lookup,
        ),
    ):
        receipt = asyncio.run(
            localnet_workload.wait_for_tx_receipt(
                clients=[client],
                tx_hash="tx-hash",
                timeout_seconds=0.0,
            )
        )

    assert receipt == {
        "height": 1200,
        "tx_index": 3,
        "success": True,
        "result": None,
        "events": [{"event": "Transfer"}],
        "chi_used": 11,
    }
    assert scan_args == {
        "node_url": "http://node-1",
        "tx_hash": "tx-hash",
        "start_height": 301,
        "end_height": 1500,
        "session": session,
    }


def test_wait_for_mempool_drain_flushes_stale_pending_tx() -> None:
    context = localnet_workload.WorkloadContext(
        _network(),
        sample_nodes=3,
        submit_node_index=0,
        round_robin_submission=True,
    )
    context._session = object()
    call_count = 0
    flush_record = localnet_workload.BroadcastRecord(
        label="mempool flush",
        contract="currency",
        function="transfer",
        rpc_url=context.nodes[1].rpc_url,
        sender="founder",
        nonce=1,
        expected_success=True,
        expected_message=None,
        response=SimpleNamespace(submitted=True, admission="accepted", message=None),
        tx_hash="flush-hash",
        final_success=True,
    )
    context.broadcast_tx = AsyncMock(return_value=flush_record)
    context.resolve_records = AsyncMock()
    polls_by_port = {}

    async def fake_fetch_json(_session, url: str, *, timeout: float):
        nonlocal call_count
        port = int(url.rsplit(":", 1)[1].split("/", 1)[0])
        round_index = polls_by_port.get(port, 0)
        polls_by_port[port] = round_index + 1
        call_count += 1
        pending = 1 if round_index == 0 and port == 27757 else 0
        return {"result": {"n_txs": str(pending)}}

    with patch.object(localnet_workload, "fetch_json", side_effect=fake_fetch_json):
        asyncio.run(
            localnet_workload.wait_for_mempool_drain(
                context,
                timeout_seconds=2.0,
                stable_polls=2,
                poll_interval_seconds=0.01,
            )
        )

    context.broadcast_tx.assert_awaited_once()
    context.resolve_records.assert_awaited_once_with([flush_record], timeout_seconds=2.0)
    assert 27657 not in polls_by_port


def _contract_heavy_signed_transactions(seed: str, *, operations: int = 4) -> list:
    signed = []

    async def broadcast_tx(**plan):
        payload = {
            "chain_id": "test-chain",
            "contract": plan["contract"],
            "function": plan["function"],
            "kwargs": plan["kwargs"],
            "nonce": plan.get("nonce") or 0,
            "sender": plan["wallet"].public_key,
            "chi_supplied": 100,
        }
        tx = localnet_workload.tr.prepare_transaction(
            localnet_workload.tr.create_tx(payload, plan["wallet"], vm_profile="xian_vm_v2")
        )
        signed.append(tx)
        return SimpleNamespace(
            response=SimpleNamespace(submitted=True, admission="accepted", message=None),
            final_success=True,
            tx_hash=tx.tx_hash,
        )

    async def reserve_nonces(_wallet, _index, *, count):
        return list(range(count))

    context = SimpleNamespace(
        founder_wallet=localnet_workload.Wallet(),
        broadcast_tx=broadcast_tx,
        contract_submission_kwargs=lambda **kwargs: kwargs,
        resolve_records=AsyncMock(),
        submission_index=lambda index: index,
        reserve_nonces=reserve_nonces,
        compare_state=AsyncMock(return_value={"ok": True, "queries": []}),
    )
    with (
        patch.object(localnet_workload, "wait_for_contract_visibility", AsyncMock()),
        patch.object(localnet_workload, "fund_wallets", AsyncMock(return_value=[])),
        patch.object(localnet_workload, "latest_block_height", AsyncMock(return_value=12)),
        patch.object(localnet_workload, "wait_for_query_predicate", AsyncMock()),
        patch.object(localnet_workload, "wait_for_mempool_drain", AsyncMock()),
        patch.object(
            localnet_workload, "summarize_committed_window_for_range", AsyncMock(return_value={})
        ),
    ):
        result = asyncio.run(
            localnet_workload.run_contract_heavy(
                context,
                seed=seed,
                operations=operations,
                wallet_count=3,
                submit_workers=2,
                receipt_resolution="concurrent",
                receipt_workers=2,
                receipt_timeout_seconds=1,
                broadcast_mode="checktx",
                rounds=8,
            )
        )
    assert result["successful_transactions"] == operations
    return [tx for tx in signed if b'"function":"crunch"' in tx.json_bytes]


@pytest.mark.parametrize("operations", [2, 4])
def test_contract_heavy_signed_payloads_keep_wallet_derivation_seed_private(operations) -> None:
    import base64
    import hashlib
    import json
    import secrets

    seed = secrets.token_urlsafe(32)
    transactions = _contract_heavy_signed_transactions(seed, operations=operations)
    assert len(transactions) == operations
    public_payloads = []
    for tx in transactions:
        serialized = tx.json_bytes
        seed_encodings = (
            seed.encode(),
            seed.encode().hex().encode(),
            base64.b64encode(seed.encode()),
        )
        leaked = any(encoded in serialized for encoded in seed_encodings)
        assert not leaked, "wallet derivation input leaked into the signed transaction"
        kwargs = json.loads(serialized)["payload"]["kwargs"]
        wallet_keys = [
            localnet_workload.derive_wallet(seed, f"contract-heavy-worker-{index}").private_key
            for index in range(3)
        ]
        key_reused = kwargs["payload"] in wallet_keys
        assert not key_reused, "public payload reused a wallet private key"
        expected = hashlib.sha256(
            f"xian-localnet-contract-heavy-payload-v1:{seed}:{kwargs['slot']}".encode()
        ).hexdigest()
        public_domain_matches = kwargs["payload"] == expected
        assert public_domain_matches, "public payload must use its distinct derivation domain"
        unprefixed_hash_reused = (
            kwargs["payload"] == hashlib.sha256(f"{seed}:{kwargs['slot']}".encode()).hexdigest()
        )
        assert not unprefixed_hash_reused, (
            "public payload must not reuse the wallet derivation domain"
        )
        public_payloads.append(kwargs["payload"])
    assert len(set(public_payloads)) == operations
    repeated = _contract_heavy_signed_transactions(seed, operations=operations)
    repeat_matches = [tx.json_bytes for tx in repeated] == [tx.json_bytes for tx in transactions]
    assert repeat_matches, "same seed and slots must produce identical signed workload transactions"


def test_confirmed_workload_waits_per_sender_and_keeps_wallets_concurrent():
    wallets = [localnet_workload.Wallet(), localnet_workload.Wallet()]
    plans = [dict(wallet=w, nonce=n, mode="confirmed") for n in (1, 0) for w in wallets]
    committed = {}
    first_calls = asyncio.Barrier(2)

    async def send(wallet, nonce, mode):
        assert mode == "checktx"
        assert committed.get(wallet.public_key, -1) == nonce - 1
        return SimpleNamespace(sender=wallet.public_key, nonce=nonce, final_success=None)

    async def confirm(records, *, timeout_seconds):
        (record,) = records
        if record.nonce == 0:
            await asyncio.wait_for(first_calls.wait(), timeout=2)
        committed[record.sender] = record.nonce
        record.final_success = True

    context = SimpleNamespace(broadcast_tx=send, resolve_records=confirm)
    result = asyncio.run(localnet_workload.broadcast_plans(context, plans, submit_workers=2))
    assert [r.nonce for r in result] == [1, 1, 0, 0]
    assert all(r.final_success for r in result)
