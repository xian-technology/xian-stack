import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from localnet_e2e_support import E2EError
from validator_rehearsal import check_votes, start, wait_for_height


def test_every_signer_must_participate_after_rejoining():
    signer = dict(session_up=True, failures_total=0, last_precommit_height=12, mode="local")
    replies = [{"signing": signer}] * 5
    check_votes(replies, 11)
    for problem in (
        dict(session_up=False),
        dict(failures_total=1),
        dict(last_precommit_height=11),
        dict(mode="none"),
    ):
        with pytest.raises(E2EError):
            check_votes([*replies[:4], {"signing": signer | problem}], 11)


def test_startup_waits_through_connection_refusal_and_slow_sync():
    rpc = SimpleNamespace(height=AsyncMock(side_effect=[ConnectionRefusedError(), 3, 5]))
    asyncio.run(wait_for_height(rpc, 4, 5))
    assert rpc.height.await_count == 3


def test_a_restart_is_over_only_when_the_network_makes_a_new_block():
    # The stopped network had already passed the wanted height.
    replies = {node: iter([7, 7, 7, 8, 8, 8]) for node in range(2)}
    seen = {}

    async def height(node):
        seen[node] = next(replies[node])
        return seen[node]

    net = SimpleNamespace(start=lambda: None)
    asyncio.run(start(net, SimpleNamespace(height=height, node_count=2), 5))
    assert seen == {0: 8, 1: 8}


def test_rehearsal_rejects_an_image_with_embedded_python(monkeypatch):
    import validator_rehearsal as gate

    monkeypatch.setattr(gate, "docker", lambda *args: "/usr/lib/libpython3.14.so")
    with pytest.raises(E2EError, match="Python"):
        gate.verify_image("fixture")
    monkeypatch.setattr(gate, "docker", lambda *args: "")
    gate.verify_image("fixture")


def test_failed_or_unmetered_simulation_must_stop_before_broadcast(monkeypatch):
    import validator_rehearsal as gate

    simulate = AsyncMock()
    monkeypatch.setattr(gate, "simulate_tx_async", simulate)
    rpc = SimpleNamespace(client=object(), urls=["ingress"])
    sponsor = SimpleNamespace(public_key="sender")
    ledger = SimpleNamespace(rpc=rpc, send=AsyncMock(return_value=4), sponsor=sponsor, nonce=0)
    for result in (dict(status=0, chi_used=0), dict(status=1, chi_used=30)):
        simulate.return_value = result
        with pytest.raises(E2EError, match="simulation"):
            asyncio.run(gate.payment(ledger, "recipient"))
    ledger.send.assert_not_awaited()
    simulate.return_value = dict(status=0, chi_used=1)
    assert asyncio.run(gate.payment(ledger, "recipient")) == 4
    ledger.send.assert_awaited_once_with(
        dict(contract="currency", function="transfer", kwargs=dict(to="recipient", amount=1))
    )


def test_all_votes_are_insufficient_if_a_validator_never_proposed():
    from validator_rehearsal import verify_network

    genesis = {"validators": [dict(address=i) for i in range(5)]}
    signer = dict(session_up=True, failures_total=0, last_precommit_height=5, mode="local")
    history = [0, 1, 2, 3, 3]

    async def request(method, params=None, node=0):
        if method == "status":
            return {"signing": signer}
        height = int(params["height"])
        assert method == "block" and height >= 1
        return {"block": {"header": {"proposer_address": history[height - 1]}}}

    rpc = SimpleNamespace(
        request=request, node_count=5, all_reach=AsyncMock(), height=AsyncMock(return_value=5)
    )
    with pytest.raises(E2EError, match="proposed"):
        asyncio.run(verify_network(rpc, genesis, 0))
    history[-1] = 4
    asyncio.run(verify_network(rpc, genesis, 0))
