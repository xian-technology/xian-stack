"""Qualify the two packaged validator profiles one at a time from the host."""

import argparse
import asyncio
import json
import tempfile
from pathlib import Path

import aiohttp
from localnet_malachite_matrict import (
    MalachiteRPC,
    create_owners,
    malachite_checkpoint_at,
    private_wallet_command,
    verify_validator_suite,
)
from localnet_matrict import (
    ATOMS,
    POOL,
    Ledger,
    enabled,
    require,
    verify_final_state,
    verify_genesis_pool_commitment,
)
from malachite_localnet import FOUNDER_ACCOUNT, FOUNDER_KEY, GENESIS, GenesisProfile
from validator_network import ValidatorNetwork, docker
from validator_snapshot import inspect_app, restore_peer
from xian_py.account_master import account_backup_from_master, create_account_master
from xian_py.hybrid import HybridWallet
from xian_py.transaction import simulate_tx_async
from xian_py.wallet import Wallet
from xian_runtime_types.encoding import decode


def check_votes(replies, after):
    for index, result in enumerate(replies):
        signer = result["signing"]
        require(
            signer["mode"] == "local"
            and signer["session_up"]
            and signer["failures_total"] == 0
            and signer["last_precommit_height"] > after,
            f"validator {index} did not vote cleanly after height {after}",
        )


async def wait_for_height(rpc, index, target):
    async with asyncio.timeout(90):
        while True:
            try:
                if await rpc.height(index) >= target:
                    return
            except (aiohttp.ClientConnectionError, ConnectionError):
                # Docker can publish the host port before the listener starts.
                pass
            await asyncio.sleep(0.25)


async def all_nodes_at(rpc, target):
    await asyncio.gather(*(wait_for_height(rpc, i, target) for i in range(rpc.node_count)))


async def start(net, rpc, target):
    """Return once every node holds the target and a block made after this start.

    A restarted network can already be past the target while its validators still
    reconnect. Its first block then takes longer than a node waits for a commit.
    """
    net.start()
    await all_nodes_at(rpc, target)
    stored = await asyncio.gather(*(rpc.height(i) for i in range(rpc.node_count)))
    await all_nodes_at(rpc, max(stored) + 1)


def sponsor(network):
    if network.genesis_profile.requires_hybrid_accounts:
        master = json.loads((network.home / FOUNDER_ACCOUNT).read_bytes())
        return HybridWallet(account_backup_from_master(master, "active"))
    return Wallet((network.home / FOUNDER_KEY).read_text().strip())


async def payment(ledger, recipient):
    tx = dict(contract="currency", function="transfer", kwargs=dict(to=recipient, amount=1))
    result = await simulate_tx_async(
        ledger.rpc.urls[0],
        dict(tx, sender=ledger.sponsor.public_key, nonce=ledger.nonce),
        session=ledger.rpc.client,
        vm_profile="xian_vm_v2",
    )
    require(result["status"] == 0 and result["chi_used"] > 0, "paid simulation failed")
    return await ledger.send(tx)


async def recover_peer(net, ledger, recipient):
    rpc = ledger.rpc
    last = rpc.node_count - 1
    net.kill(last)
    before = await rpc.height(0)
    paid = await payment(ledger, recipient)
    await wait_for_height(rpc, 0, max(paid, before + 4))
    target = await rpc.height(0)
    net.start(last)
    await wait_for_height(rpc, last, target + 2)
    return await ledger.checkpoint(paid)


async def verify_network(rpc, genesis, after):
    await rpc.all_reach(after + 5)
    replies = await asyncio.gather(*(rpc.request("status", node=i) for i in range(rpc.node_count)))
    check_votes(replies, after)
    expected = {v["address"] for v in genesis["validators"]}
    proposers = set()
    for height in range(1, await rpc.height(0) + 1):
        block = await rpc.request("block", {"height": str(height)})
        proposers.add(block["block"]["header"]["proposer_address"])
    require(proposers == expected, "not every validator proposed a committed block")


async def exercise_pool(net, ledger, genesis, js):
    rpc = ledger.rpc
    await verify_validator_suite(rpc, genesis)
    state = {r["key"]: r["value"] for r in genesis["abci_genesis"]["genesis"]}
    pool_id = state["__matrict_pool_id"]
    verify_genesis_pool_commitment(genesis, pool_id)
    chain = net.network.chain_id
    owners = create_owners(private_wallet_command(js), net.home, chain, pool_id)
    dest = create_account_master(chain, policy_version=2)["sender"]
    funded = await enabled(ledger, owners, dest, wallet_rpc_url=rpc.urls[0])
    return funded, dest, pool_id


async def verify_spent(ledger, funded, dest, pool_id):
    height = await ledger.send(
        funded.payment, ok=False, expected_error="AssertionError('Note already spent.')"
    )
    final, _ = await verify_final_state(
        ledger, height, pool_id, dest, funded.start_balance, funded.payout_before
    )
    require(final["ledger_sha256"] == funded.final["ledger_sha256"], "pool history changed")


async def snapshot_recovery(net, ledger, recipient):
    rpc = ledger.rpc
    last = rpc.node_count - 1
    net.stop(last)
    point = inspect_app(net, last)
    await wait_for_height(rpc, 0, point["height"] + 1)
    trusted = await malachite_checkpoint_at(rpc, point["height"], 0)
    paid = await payment(ledger, recipient)
    await wait_for_height(rpc, 0, paid + 2)
    net.stop()
    report = restore_peer(net, last, point, trusted)
    await start(net, rpc, paid + 2)
    status = await rpc.request("status", node=last)
    require(status["signing"]["mode"] == "replica", "restored peer can sign")
    require(await ledger.atoms(recipient, last) == 3 * ATOMS, "replica missed payment")
    return {"snapshot": report, "caught_up": await ledger.checkpoint(paid)}


async def rehearse(net, js):
    network = net.network
    genesis = decode((net.home / GENESIS).read_bytes())
    private = network.genesis_profile == GenesisProfile.MATRICT
    recipient = Wallet().public_key
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as client:
        rpc = MalachiteRPC(client, net.urls)
        await start(net, rpc, 2)
        ledger = Ledger(
            rpc, sponsor(network), network.chain_id, checkpoint_at=malachite_checkpoint_at
        )
        if private:
            pool = await exercise_pool(net, ledger, genesis, js)
        else:
            for i in range(rpc.node_count):
                require(not await ledger.state("__runtime_features.matrict", i), "pool enabled")
                require(await ledger.state(POOL + ".note_count", i) is None, "pool state found")
            await payment(ledger, recipient)
        initial = await ledger.checkpoint(ledger.receipts[-1]["height"])
        net.stop()

    async with aiohttp.ClientSession(timeout=timeout) as client:
        rpc = ledger.rpc = MalachiteRPC(client, net.urls)
        await start(net, rpc, initial["height"] + 2)
        require(await ledger.checkpoint(initial["height"]) == initial, "restart changed history")
        if private:
            await verify_spent(ledger, *pool)
            await payment(ledger, recipient)
        checkpoint = await recover_peer(net, ledger, recipient)
        await verify_network(rpc, genesis, checkpoint["height"])
        for i in range(rpc.node_count):
            require(await ledger.atoms(recipient, i) == 2 * ATOMS, "wrong payment total")
        recovery = await snapshot_recovery(net, ledger, recipient)
        return {"checkpoint": checkpoint, "receipts": ledger.receipts, **recovery}


def verify_image(image_id):
    found = docker(
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--entrypoint",
        "/usr/bin/find",
        image_id,
        "/usr",
        "/opt",
        "(",
        "-name",
        "python*",
        "-executable",
        "-type",
        "f",
        "-o",
        "-name",
        "libpython*.so*",
        ")",
    )
    require(not found, f"Python found in validator image: {found}")


def run(image, js):
    image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    verify_image(image_id)
    for profile in (GenesisProfile.STANDARD, GenesisProfile.MATRICT):
        with tempfile.TemporaryDirectory() as work:
            net = ValidatorNetwork(Path(work) / "chain", image_id)
            try:
                net.initialize(profile)
                net.install()
                result = asyncio.run(rehearse(net, js))
                net.stop()
                print(json.dumps(dict(profile=profile, image=image_id, **result)), flush=True)
            finally:
                net.cleanup()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--xian-js-dir", required=True, type=Path)
    args = parser.parse_args()
    run(args.image, args.xian_js_dir)
