"""Full-suite automatic pruning on a separate, transfer-only five-validator chain."""

import asyncio
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from localnet_chain_checks import STACK, agreement, command, require, rpc, wait_height
from localnet_common import E2EClient, fetch_json
from localnet_malachite_runtime import NativeRuntime
from malachite_localnet import FOUNDER_KEY, GENESIS, Localnet, require_available_ports
from xian.evidence_policy import EVIDENCE_POLICY_KEY, UNBONDING_PERIOD_KEY, EvidencePolicy
from xian.genesis_builder import hash_state_changes, update_network_genesis
from xian.state_root import compute_exported_state_root
from xian_accounts import Ed25519Account
from xian_py import Wallet
from xian_runtime_types.encoding import decode

CHAIN_ID = "xian-pruning-e2e"
KEEP = 12
AGE_NS = 2_000_000_000


def short_window(home):
    # This disposable chain has no staking operations or unbonding obligations.
    # A configured unbonding period would require at least a full day of retention.
    path = home / GENESIS
    genesis = decode(path.read_bytes())
    require(genesis["chain_id"] == CHAIN_ID, "wrong chain for pruning fixture")
    state = genesis["abci_genesis"]
    entries = state["genesis"]
    entries[:] = [row for row in entries if row["key"] != UNBONDING_PERIOD_KEY]
    [row] = [entry for entry in entries if entry["key"] == EVIDENCE_POLICY_KEY]
    row["value"] = replace(
        EvidencePolicy.from_state(row["value"]),
        max_age_num_blocks=3,
        base_max_age_duration=AGE_NS,
        target_max_age_duration=AGE_NS,
    ).to_state()
    founder = Ed25519Account((home / FOUNDER_KEY).read_text().strip())
    require(state["origin"]["sender"] == founder.public_key, "unexpected pruning fixture signer")
    state["hash"] = compute_exported_state_root(state).hex()
    state["origin"]["signature"] = founder.sign_msg(hash_state_changes(entries))
    update_network_genesis(path, abci_genesis=state)


class PruningRuntime(NativeRuntime):
    def node_settings(self, node):
        config = super().node_settings(node)
        if node.index == 0:
            config["retention"] = {
                "profile": "validator",
                "keep_blocks": KEEP,
                "archive_confirmed": True,
            }
        return config


async def require_missing(session, url, method, item, **params):
    reply = await fetch_json(session, f"{url}/{method}", params=params)
    error = reply.get("error", {})
    require(
        "result" not in reply
        and error.get("code") == -32603
        and error.get("data") == f"{method} ({item}) not found",
        f"expected pruned {method} {item}, received {reply}",
    )


async def bounds(session, node):
    info = (await rpc(session, node, "status"))["sync_info"]
    return int(info["earliest_block_height"]), int(info["latest_block_height"])


async def wait_pruned(session, node, old_height):
    async with asyncio.timeout(60):
        while True:
            floor, head = await bounds(session, node)
            if floor > old_height:
                require(head - floor + 1 >= KEEP, "pruning removed part of the retained window")
                return floor
            await asyncio.sleep(0.25)


async def transfer(client, recipient):
    payment = await client.send_tx(
        "currency", "transfer", {"amount": 1, "to": recipient}, wait_for_tx=True
    )
    require(
        payment.finalized and payment.receipt.success, f"pruning payment failed: {payment.message}"
    )
    return int(payment.receipt.raw["result"]["height"]), payment.tx_hash.upper()


async def history(session, node, payment):
    h, tx_hash = payment
    await wait_height(session, node, h, timeout=30)
    block = await rpc(session, node, "block", height=h)
    receipt = await rpc(session, node, "tx", hash="0x" + tx_hash)
    require(int(receipt["height"]) == h, "unexpected transaction height")
    return block, receipt


async def check_expired(session, validator, archive, old, original):
    h, tx_hash = old
    await require_missing(session, validator.rpc_url, "block", str(h), height=h)
    await require_missing(session, validator.rpc_url, "tx", tx_hash, hash="0x" + tx_hash)
    require((await bounds(session, archive))[0] == 1, "archive history floor changed")
    require(await history(session, archive, old) == original, "archive lost the original payment")


async def check_archive(session, archive, through):
    for h in range(1, through + 1):
        block = await rpc(session, archive, "block", height=h)
        results = await rpc(session, archive, "block_results", height=h)
        require(
            int(block["block"]["header"]["height"]) == h == int(results["height"]),
            f"archive gap at height {h}",
        )


async def exercise(runtime, session, client):
    nodes = runtime.network.nodes
    validator, archive = nodes[:2]
    await asyncio.gather(*(wait_height(session, n, 2, timeout=45) for n in nodes))
    recipient = Wallet().public_key
    old = await transfer(client, recipient)
    original = await history(session, validator, old)
    require(await history(session, archive, old) == original, "initial payment disagreement")
    await wait_pruned(session, validator, old[0])
    await check_expired(session, validator, archive, old, original)

    recent = await transfer(client, recipient)
    expected = await history(session, validator, recent)
    require(await history(session, archive, recent) == expected, "recent payment disagreement")
    floor, _ = await bounds(session, validator)
    await runtime.stop_node(validator)
    await runtime.start_nodes([validator])
    await wait_height(session, validator, recent[0] + 1, timeout=45)
    reopened, _ = await bounds(session, validator)
    require(reopened >= floor, "restart reset the retained history floor")
    await check_expired(session, validator, archive, old, original)
    require(await history(session, validator, recent) == expected, "restart lost recent history")

    final = await transfer(client, recipient)
    require(final[0] > recent[0], "no new committed payment after restart")
    confirmed = await history(session, archive, final)
    require(await history(session, validator, final) == confirmed, "post-restart disagreement")
    progressed = await wait_pruned(session, validator, reopened)
    await check_archive(session, archive, final[0])
    consensus = await agreement(session, nodes, window=3)
    return {
        "keep_blocks": KEEP,
        "pruned_height": old[0],
        "retained_height": recent[0],
        "floor_before_restart": floor,
        "floor_after_restart": reopened,
        "floor_after_progress": progressed,
        "post_restart_height": final[0],
        "archive_through": final[0],
        "consensus": consensus,
    }


async def live_pruning(runner, session, offset):
    home = runner.output_dir / "pruning-malachite"
    await command(
        sys.executable,
        STACK / "scripts/backend.py",
        "malachite-localnet-init",
        "--home",
        home,
        "--nodes",
        len(runner.nodes),
        "--port-offset",
        offset,
        "--chain-id",
        CHAIN_ID,
        timeout=240,
    )
    network = Localnet.load(home)
    require_available_ports(network)
    short_window(home)
    wallet = Wallet((home / FOUNDER_KEY).read_text().strip())
    with tempfile.TemporaryDirectory(prefix="xian-prune-", dir="/tmp") as sockets:
        runtime = PruningRuntime(
            network, runner.native.app_bin, runner.native.node_bin, Path(sockets)
        )
        try:
            await runtime.links.start(network)
            await runtime.start_nodes(network.nodes)
            async with E2EClient(
                network.nodes[0].rpc_url, CHAIN_ID, wallet, session=session
            ) as client:
                return await exercise(runtime, session, client)
        finally:
            await runtime.close()
