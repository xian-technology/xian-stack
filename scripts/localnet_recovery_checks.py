"""Real process-failure and quorum recovery phases for the five-node harness."""

from __future__ import annotations

import asyncio

from localnet_chain_checks import (
    CURRENCY_TRANSFER_CHI,
    agreement,
    broadcast,
    height,
    prepared,
    query,
    receipt,
    require,
    rpc,
    wait_height,
    wallet,
)


async def verify_quorum_payment(runner, session, tx, signer, recipient, nonce, amount):
    receipts = await asyncio.gather(*(receipt(session, node, tx) for node in runner.nodes))
    committed = receipts[0]
    require(
        all(other == committed for other in receipts),
        "Validators disagreed on the recovered transfer receipt",
    )
    for node in runner.nodes:
        require(
            await query(session, node, f"/get/currency.balances:{recipient.public_key}") == amount,
            f"{node.moniker}: quorum transfer was lost or applied more than once",
        )
        require(
            await query(session, node, f"/get/__n.{signer.public_key}:") == nonce,
            f"{node.moniker}: unexpected quorum transfer nonce",
        )
    return {
        "tx_hash": tx.tx_hash,
        "height": int(committed["height"]),
        "nonce": nonce,
        "recipient_balance": amount,
    }


async def quorum_phase(runner, session):
    validators = (await rpc(session, runner.nodes[0], "validators"))["validators"]
    powers = {v["address"]: int(v["voting_power"]) for v in validators}
    node_powers = []
    for node in runner.nodes:
        address = (await rpc(session, node, "status"))["validator_info"]["address"]
        node_powers.append(powers[address])
    total = sum(node_powers)
    require(sum(node_powers[:4]) * 3 > total * 2, "4-node group must hold quorum")
    require(
        sum(node_powers[:3]) * 3 <= total * 2 and sum(node_powers[3:]) * 3 <= total * 2,
        "3/2 groups must both lack quorum",
    )
    signer = wallet(runner, "quorum-transfer-sender")
    recipient = wallet(runner, "quorum-transfer-recipient")
    await runner.fund_wallets(session, [signer], amount=150)

    def payment(nonce):
        return prepared(
            runner,
            signer,
            nonce,
            "currency",
            "transfer",
            {"amount": 1, "to": recipient.public_key},
            chi=CURRENCY_TRANSFER_CHI,
        )

    first = payment(0)
    async with runner.peer_partition(runner.nodes[4:]):
        start = await height(session, runner.nodes[0])
        await broadcast(session, runner.nodes[0], first)
        committed = await receipt(session, runner.nodes[0], first)
        require(int(committed["height"]) > start, "Transfer did not commit during the 4/1 split")
        end = await wait_height(session, runner.nodes[0], start + 3)
    await agreement(session, runner.nodes)
    first_payment = await verify_quorum_payment(runner, session, first, signer, recipient, 0, 1)
    checks = [{"split": "4/1", "start_height": start, "end_height": end, "payment": first_payment}]
    async with runner.peer_partition(runner.nodes[3:]):
        # Allow an in-flight commit to finish before measuring the halt.
        await asyncio.sleep(3)
        before = [await height(session, n) for n in runner.nodes]
        await asyncio.sleep(15)
        after = [await height(session, n) for n in runner.nodes]
        require(before == after, f"Blocks advanced without quorum: {before} -> {after}")
    await agreement(session, runner.nodes)
    second = payment(1)
    # Use the previously isolated side as the RPC entry point after healing.
    await broadcast(session, runner.nodes[4], second)
    second_payment = await verify_quorum_payment(runner, session, second, signer, recipient, 1, 2)
    checks.append(
        {
            "split": "3/2",
            "heights_before": before,
            "heights_after": after,
            "payment": second_payment,
        }
    )
    consensus = await agreement(session, runner.nodes)
    before_restart = max(consensus["heights"].values())
    await runner.restart_localnet_and_wait_ready(session)
    await wait_height(session, runner.nodes[0], before_restart + 1)
    return {
        "partitions": checks,
        "voting_powers": node_powers,
        "whole_network_restart": True,
        "consensus": await agreement(session, runner.nodes),
    }
