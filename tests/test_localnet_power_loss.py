import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import localnet_malachite_recovery as recovery
from localnet_e2e_support import E2EError


@pytest.fixture
def network(monkeypatch):
    """Two validators, each with a real node and application process, and one shared chain."""
    names = ["node-0", "node-1"]
    chain = SimpleNamespace(blocks={name: "kept" for name in names}, signals=[], started=0)
    native = SimpleNamespace(nodes={}, apps={}, network=SimpleNamespace(nodes=names))

    async def start_nodes(nodes):
        chain.started += 1
        for role in (native.nodes, native.apps):
            role.update({name: subprocess.Popen(["sleep", "60"]) for name in nodes})

    native.start_nodes = start_nodes

    async def stop_node_runtime(node):
        for role in (native.nodes, native.apps):
            chain.signals.append(role.pop(node.moniker).wait(timeout=5))

    async def rpc(session, node, method, **params):
        assert (method, params) == ("block", {"height": 9})
        return {"block_id": chain.blocks[node.moniker]}

    async def height(session, node):
        return 9 if node.moniker == "node-1" else 8

    async def wait_height(session, node, target):
        assert (chain.started, target) == (2, 12)

    async def agreement(session, nodes):
        return "equal"

    for function in (rpc, height, wait_height, agreement):
        monkeypatch.setattr(recovery, function.__name__, function)
    runner = SimpleNamespace(
        native=native,
        nodes=[SimpleNamespace(moniker=name) for name in names],
        stop_node_runtime=stop_node_runtime,
    )
    asyncio.run(start_nodes(names))
    chain.check = lambda: asyncio.run(recovery.power_loss(runner, object()))
    yield chain
    for process in (*native.nodes.values(), *native.apps.values()):
        process.kill()
        process.wait()


def test_power_loss_kills_every_process_and_keeps_the_last_block(network):
    assert network.check() == {"height": 9, "anchor": "equal"}
    assert network.signals == [-9] * 4


def test_power_loss_reports_a_validator_that_lost_the_last_block(network, monkeypatch):
    async def restarted_with_other_block(session, node, target):
        network.blocks["node-1"] = "other"

    monkeypatch.setattr(recovery, "wait_height", restarted_with_other_block)
    with pytest.raises(E2EError, match="node-1: lost block 9"):
        network.check()
