"""Live nonce lifecycle and block/transaction boundary checks."""

from __future__ import annotations

import asyncio
import base64
import json
import math

from localnet_chain_checks import (
    CURRENCY_TRANSFER_CHI,
    PROBE_SOURCE,
    agreement,
    broadcast,
    config_path,
    deploy,
    execution,
    prepared,
    query,
    receipt,
    require,
    rpc,
    wait_height,
    wallet,
    write_config,
)
from localnet_recovery_checks import peer_partition
from localnet_sync_checks import set_config
from xian.fee_policy import TxFeePolicy


async def nonce_phase(runner, session):
    from localnet_runtime_safety_checks import zero_chi_check

    zero_chi = await zero_chi_check(runner, session)
    signer, recipient = wallet(runner, "nonce-signer"), wallet(runner, "nonce-recipient")
    await runner.fund_wallets(session, [signer], amount=250)
    ingress = runner.nodes[0]
    next_nonce_path = f"/get_next_nonce/{signer.public_key}"

    def transfer(nonce, amount):
        return prepared(
            runner,
            signer,
            nonce,
            "currency",
            "transfer",
            {"amount": amount, "to": recipient.public_key},
            chi=CURRENCY_TRANSFER_CHI,
        )

    async def reject_jump(nonce):
        result = await broadcast(session, ingress, transfer(nonce, 1), accepted=False)
        require("nonce" in result.get("log", "").lower(), f"Unexpected rejection: {result}")
        return result

    higher = transfer(7, 1)
    lower = transfer(0, 70)
    duplicate_nonce = transfer(7, 71)
    checks = {}
    async with peer_partition(runner, runner.nodes[3:]):
        # The connected validators lack quorum. Both gaps and competing
        # pending transactions can be admitted without advancing chain state.
        await asyncio.sleep(3)
        checks["gap_admitted"] = await broadcast(session, ingress, higher)
        checks["excessive_first_nonce_rejected"] = await reject_jump(1024)
        checks["lower_after_higher_admitted"] = await broadcast(session, ingress, lower)
        checks["same_pending_nonce_admitted"] = await broadcast(session, ingress, duplicate_nonce)
        require(
            await query(session, ingress, next_nonce_path) == 0, "Pending tx advanced chain nonce"
        )

    checks["first_receipt"] = await receipt(session, ingress, higher)
    checks["consumed_nonce_rejected"] = await broadcast(
        session, ingress, transfer(7, 2), accepted=False
    )
    checks["skipped_nonce_rejected"] = await broadcast(
        session, ingress, transfer(0, 2), accepted=False
    )

    failed = prepared(
        runner, signer, 12, "con_missing_nonce_probe", "run", {}, chi=CURRENCY_TRANSFER_CHI
    )
    await broadcast(session, ingress, failed)
    checks["failed_execution_receipt"] = await receipt(session, ingress, failed, success=False)
    require(
        "con_missing_nonce_probe" in json.dumps(execution(checks["failed_execution_receipt"])),
        "Higher nonce did not reach contract execution",
    )
    checks["excessive_jump_rejected"] = await reject_jump(1037)
    checks["wire_maximum_rejected"] = await reject_jump(2**53 - 1)
    after = transfer(1036, 1)
    await broadcast(session, ingress, after)
    await receipt(session, ingress, after)
    consensus = await agreement(session, runner.nodes)
    for node in runner.nodes:
        require(
            await query(session, node, next_nonce_path) == 1037, "Committed nonce did not converge"
        )
        balance = await query(session, node, f"/get/currency.balances:{recipient.public_key}")
        require(balance == 2, "Superseded transactions changed the recipient balance")
        mempool = await rpc(session, node, "num_unconfirmed_txs")
        require(int(mempool["n_txs"]) == 0, "Rechecks left superseded transactions queued")
    return {"checks": checks, "zero_chi_rejection": zero_chi, "consensus": consensus}


async def limits_phase(runner, session):
    originals = {}
    try:
        # Full-size blocks take longer to gossip at the configured P2P bandwidth
        # than the ordinary three-second proposal window on a shared host.
        for node in runner.nodes:
            path = config_path(node).with_name("config.toml")
            originals[path] = path.read_text()
            write_config(
                path,
                set_config(
                    originals[path],
                    "consensus",
                    {
                        "timeout_propose": "30s",
                        "timeout_prevote": "10s",
                        "timeout_precommit": "10s",
                    },
                ),
            )
        await runner.restart_localnet_and_wait_ready(session, require_additional_block=False)
        await agreement(session, runner.nodes, window=1)
        result = await limits_workload(runner, session)
        result["proposal_timeout"] = "30s"
        return result
    finally:
        for path, original in originals.items():
            write_config(path, original)
        await runner.restart_localnet_and_wait_ready(session, require_additional_block=False)
        await agreement(session, runner.nodes, window=1)


def admitted_size(max_tx, policy):
    return min(max_tx, policy.max_tx_chi * policy.minimums.bytes_per_chi)


def sized_probe(runner, signer, name, size, chi):
    def signed(blob):
        return prepared(runner, signer, 0, name, "sized", {"blob": blob}, chi=chi)

    # The ordinary signed envelope uses two hex bytes per ASCII character.
    length = (size - len(signed("").submitted_bytes)) // 2
    return signed("x" * length)


async def check_size_rejections(session, node, sized, signer, max_tx, boundary):
    rejected = await broadcast(session, node, sized(signer, max_tx + 2), accepted=False)
    if boundary < max_tx:
        require("size limit" in rejected.get("log", ""), "Expected a node size rejection")
        over = sized(signer, boundary + 2)
        refused = await broadcast(session, node, over, accepted=False)
        require("below the minimum" in refused.get("log", ""), "Expected a wire fee rejection")
    return rejected


async def limits_workload(runner, session, *, max_block=None, max_tx=None):
    name = await deploy(runner, session, "block-limits", PROBE_SOURCE)
    native_limits = max_block is not None and max_tx is not None
    if not native_limits:
        params = await rpc(session, runner.nodes[0], "consensus_params")
        max_block = int(params["consensus_params"]["block"]["max_bytes"])
        import tomllib

        comet = tomllib.loads(config_path(runner.nodes[0]).with_name("config.toml").read_text())
        max_tx = int(comet["mempool"]["max_tx_bytes"])
    require(
        4096 <= max_tx <= 4 * 1024 * 1024 and max_block <= 32 * 1024 * 1024,
        "Boundary workload requires bounded localnet limits",
    )
    policy = TxFeePolicy.from_chain_state(
        await query(session, runner.nodes[0], "/get/__fee_policy"),
        await query(session, runner.nodes[0], "/get/__chi_minimums"),
    )
    boundary = admitted_size(max_tx, policy)
    count = math.ceil(max_block / (boundary * 0.75)) + 2
    signers = [wallet(runner, f"limits-{i}") for i in range(count + 2)]
    await runner.fund_wallets(session, signers, amount=1000)

    def sized(signer, size):
        return sized_probe(runner, signer, name, size, policy.max_tx_chi)

    exact = sized(signers[0], boundary)
    require(len(exact.submitted_bytes) == boundary, "Could not construct exact-size transaction")
    node = runner.nodes[0]
    rejection = await check_size_rejections(session, node, sized, signers[-1], max_tx, boundary)
    txs = [exact] + [sized(w, int(boundary * 0.75)) for w in signers[1:count]]
    total = sum(len(tx.submitted_bytes) for tx in txs)
    require(total > max_block, "Boundary workload does not exceed one block")
    async with peer_partition(runner, runner.nodes[3:]):
        await asyncio.sleep(3)
        for tx in txs:
            await broadcast(session, runner.nodes[0], tx)
    receipts = [await receipt(session, runner.nodes[0], tx, timeout=180) for tx in txs]
    heights = sorted({int(r["height"]) for r in receipts})
    require(len(heights) >= 2, "Oversized aggregate workload fit in one block")
    blocks = []
    for h in heights:
        block = (await rpc(session, runner.nodes[0], "block", height=h))["block"]
        tx_bytes = sum(len(base64.b64decode(tx)) for tx in block["data"]["txs"] or [])
        require(tx_bytes <= max_block, f"Block {h} exceeds configured byte limit")
        report = {"height": h, "transaction_bytes": tx_bytes}
        if not native_limits:
            metadata = await rpc(session, runner.nodes[0], "blockchain", minHeight=h, maxHeight=h)
            block_size = int(metadata["block_metas"][0]["block_size"])
            require(block_size <= max_block, f"Serialized block {h} exceeds the configured limit")
            report["block_bytes"] = block_size
        blocks.append(report)
    # Meter exhaustion must fail the call while preserving later progress.
    budget = policy.minimums.min_tx_chi
    exhausted = prepared(runner, signers[-2], 0, name, "work", {"rounds": 100000}, chi=budget)
    await broadcast(session, runner.nodes[0], exhausted)
    failed = await receipt(session, runner.nodes[0], exhausted, success=False)
    exhausted_execution = execution(failed)
    require(exhausted_execution["chi_used"] == budget, "Compute test did not exhaust its budget")
    failure_text = str(exhausted_execution.get("result", "")).lower()
    require(
        "out of chi" in failure_text,
        "Execution limit case failed for an unexpected reason",
    )
    for node in runner.nodes:
        require(
            await query(session, node, f"/get/{name}.counts:work-started") is None,
            "Compute exhaustion persisted a partial contract write",
        )
    recovery = prepared(runner, signers[-2], 1, name, "bump", {"key": "after-limit"})
    await broadcast(session, runner.nodes[0], recovery)
    await receipt(session, runner.nodes[0], recovery)
    await wait_height(session, runner.nodes[0], max(heights) + 1)
    return {
        "contract": name,
        "max_tx_bytes": max_tx,
        "admitted_tx_bytes": boundary,
        "max_block_bytes": max_block,
        "aggregate_bytes": total,
        "blocks": blocks,
        "oversized_rejection": rejection,
        "execution_limit_receipt": failed,
        "consensus": await agreement(session, runner.nodes),
    }
