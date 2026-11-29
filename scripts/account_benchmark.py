"""Measure paid transfers through four real validators on a disposable local chain."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
import resource
import secrets
import statistics
import time
from pathlib import Path

import aiohttp
from account_benchmark_network import CHAIN_ID, NODES, identity, network


def committed_ids(block, results):
    txs = block["block"]["data"]["txs"] or []
    receipts = results["txs_results"] or []
    if len(txs) != len(receipts):
        raise ValueError("receipt count differs from block transaction count")
    return [
        (hashlib.sha256(base64.b64decode(tx, validate=True)).hexdigest().upper(), int(r["code"]))
        for tx, r in zip(txs, receipts)
    ]


def prepare(scheme, lanes, operations, *, strict=False):
    from xian_py.transaction import create_tx, prepare_transaction
    from xian_py.wallet import Wallet

    wallets, records = [], {}
    if scheme == "legacy":
        wallets = [Wallet() for _ in range(lanes + 1)]
    else:
        from xian_py.account_master import MasterAccountTransitionDraft
        from xian_py.hybrid import HybridWallet

        for _ in range(lanes + 1):
            draft = MasterAccountTransitionDraft.create(CHAIN_ID, policy_version=2 if strict else 1)
            wallet = HybridWallet(draft.active)
            records[wallet.public_key] = wallet.public_record
            wallets.append(wallet)
    recipient = wallets.pop().public_key
    started = time.monotonic()
    cpu_started = time.process_time()
    txs = []
    for i in range(operations):
        wallet = wallets[i % lanes]
        payload = dict(
            sender=wallet.public_key,
            chain_id=CHAIN_ID,
            nonce=i // lanes,
            chi_supplied=2000,
            contract="currency",
            function="transfer",
            kwargs=dict(to=recipient, amount=1),
        )
        tx = prepare_transaction(create_tx(payload, wallet))
        if strict and scheme == "hybrid" and not tx.submitted_bytes.startswith(b"XIAN\x01"):
            raise ValueError("strict spend did not use the compact wire format")
        txs.append(tx)
    return (
        wallets,
        records,
        recipient,
        txs,
        time.monotonic() - started,
        time.process_time() - cpu_started,
    )


class LocalnetRPC:
    def __init__(self, client, base_port, processes, node_count=NODES):
        self.client = client
        self.base_port = base_port
        self.processes = processes
        self.node_count = node_count

    async def request(self, method, params=None, node=0):
        url = f"http://127.0.0.1:{self.base_port + 2 * node + 1}"
        async with self.client.post(
            url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        ) as response:
            data = await response.json()
        if "error" in data:
            raise ValueError(f"{method}: {data['error']}")
        return data["result"]

    async def height(self, node):
        return int((await self.request("status", node=node))["sync_info"]["latest_block_height"])

    def check_nodes(self):
        if any(p.poll() is not None for p in self.processes):
            raise RuntimeError("node exited; inspect the private output directory logs")

    async def all_reach(self, target):
        async with asyncio.timeout(90):
            while True:
                self.check_nodes()
                try:
                    if (
                        min(await asyncio.gather(*(self.height(i) for i in range(self.node_count))))
                        >= target
                    ):
                        return
                except aiohttp.ClientConnectionError:
                    pass
                await asyncio.sleep(0.1)


async def submit_lane(rpc, args, txs, start, submitted, index):
    for i in range(index, len(txs), args.wallets):
        await asyncio.sleep(max(0, start + i / args.rate - time.monotonic()))
        tx = txs[i]
        submitted[tx.tx_hash] = time.monotonic()
        result = await rpc(
            "broadcast_tx_sync", {"tx": base64.b64encode(tx.submitted_bytes).decode()}
        )
        if int(result["code"]) or result["hash"] != tx.tx_hash:
            raise ValueError(f"CheckTx at operation {i}: {result}")


async def observe(rpc, first, submitted, confirmed, blocks, start, expected):
    cursor = first
    while len(confirmed) < expected:
        rpc.check_nodes()
        tip = await rpc.height(0)
        while cursor <= tip:
            params = {"height": str(cursor)}
            try:
                results = await rpc.request("block_results", params)
            except ValueError as error:
                # BlockStore can expose the tip before its ABCI results are persisted.
                if f"could not find results for height #{cursor}" in str(error):
                    break
                raise
            block = await rpc.request("block", params)
            rows = committed_ids(block, results)
            now = time.monotonic()
            for txid, code in rows:
                if code or txid not in submitted or txid in confirmed:
                    raise ValueError(f"unexpected committed result at height {cursor}, code {code}")
                confirmed[txid] = now - submitted[txid]
            blocks.append(
                dict(
                    height=cursor,
                    txs=len(rows),
                    observed_s=round(now - start, 3),
                    dispatched=len(submitted),
                    committed=len(confirmed),
                    host_load_1m=round(os.getloadavg()[0], 2),
                )
            )
            cursor += 1
        await asyncio.sleep(0.05)


def commit_vote_size(votes, suite, node_count=NODES):
    commits = [vote for vote in votes if int(vote["block_id_flag"]) == 2]
    if len({vote["validator_address"] for vote in commits}) * 3 <= 2 * node_count:
        raise ValueError("commit lacks a distinct validator quorum")
    expected = 64 if suite == "ed25519" else 3309
    if any(len(base64.b64decode(vote["signature"], validate=True)) != expected for vote in commits):
        raise ValueError("unexpected commit signature length")
    return expected


async def verify_commits(rpc, height, suite, recipient, operations):
    hashes, block_ids = set(), set()
    for i in range(NODES):
        head = (await rpc("block", {"height": str(height)}, i))["block"]
        hashes.add(head["header"]["app_hash"])
        block_ids.add(head["last_commit"]["block_id"]["hash"])
        size = commit_vote_size(head["last_commit"]["signatures"], suite)
        response = (await rpc("abci_query", {"path": "/get/currency.balances:" + recipient}, i))[
            "response"
        ]
        if int(response["code"]) or json.loads(base64.b64decode(response["value"])) != operations:
            raise ValueError("committed recipient balance disagrees with successful transfers")
    if len(hashes) != 1 or len(block_ids) != 1:
        raise ValueError("validator commit or app hash does not match the profile")
    return hashes.pop(), size


def require_rejected(result):
    if not int(result["code"]):
        raise ValueError("retired legacy key was admitted after enrollment")


async def rehearse_migration(rpc, directory, legacy):
    from xian_py.account_master import MasterAccountTransitionDraft
    from xian_py.hybrid import HybridWallet
    from xian_py.transaction import create_tx, prepare_transaction
    from xian_py.wallet import Wallet

    def wire(signed):
        tx = prepare_transaction(signed)
        return {"tx": base64.b64encode(tx.submitted_bytes).decode()}

    async def commit(signed):
        result = await rpc.request("broadcast_tx_commit", wire(signed))
        if int(result["check_tx"]["code"]) or int(result["tx_result"]["code"]):
            raise ValueError("migration rehearsal transaction failed")
        await rpc.all_reach(int(result["height"]) + 1)
        return int(result["height"])

    sender = legacy.public_key
    draft = MasterAccountTransitionDraft(CHAIN_ID, sender, 0, policy_version=1)
    password = secrets.token_urlsafe(32)
    path = directory / "migration-master.json"
    path.write_text(draft.export_master_backup(password))
    draft.verify_master_backup(path.read_text(), password)
    payload = dict(
        sender=sender,
        chain_id=CHAIN_ID,
        nonce=0,
        chi_supplied=2000,
        contract="_accounts",
        function="enroll",
        kwargs={"record": draft.active["record"]},
    )
    enrolled = await commit(draft.sign(payload, legacy.private_key))
    spend = dict(
        payload,
        contract="currency",
        function="transfer",
        nonce=1,
        kwargs={"to": Wallet().public_key, "amount": 1},
    )
    require_rejected(await rpc.request("broadcast_tx_sync", wire(create_tx(spend, legacy))))
    spent = await commit(create_tx(spend, HybridWallet(draft.active)))
    for node in range(NODES):
        record = (
            await rpc.request("abci_query", {"path": "/get/_accounts.records:" + sender}, node)
        )["response"]
        if (
            int(record["code"])
            or json.loads(base64.b64decode(record["value"])) != draft.active["record"]
        ):
            raise ValueError("migrated account record differs across validators")
    return dict(enrollment_height=enrolled, legacy_spend_rejected=True, hybrid_spend_height=spent)


async def measure(args, processes, txs, recipient, migrating=None):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as client:
        rpc = LocalnetRPC(client, args.base_port, processes)
        await rpc.all_reach(2)
        migration = await rehearse_migration(rpc, args.output, migrating) if migrating else None
        first = await rpc.height(0) + 1
        submitted, confirmed = {}, {}
        blocks = []
        # Presigning removes wallet speed from the offered rate; report it separately.
        start = time.monotonic()
        async with asyncio.timeout(args.timeout):
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(
                    observe(rpc, first, submitted, confirmed, blocks, start, len(txs))
                )
                for index in range(args.wallets):
                    tasks.create_task(submit_lane(rpc.request, args, txs, start, submitted, index))
        final = max(b["height"] for b in blocks if b["txs"])
        elapsed = next(b["observed_s"] for b in blocks if b["height"] == final)
        await rpc.all_reach(final + 1)
        app_hash, signature_size = await verify_commits(
            rpc.request, final + 1, args.validators, recipient, len(txs)
        )
    latencies = sorted(confirmed.values())
    return dict(
        migration=migration,
        committed=len(confirmed),
        end_to_end_tps=len(confirmed) / elapsed,
        elapsed_s=elapsed,
        p50_s=statistics.median(latencies),
        p95_s=latencies[math.ceil(len(txs) * 0.95) - 1],
        submission_span_s=max(submitted.values()) - start,
        blocks=blocks,
        common_height=final + 1,
        common_app_hash=app_hash,
        commit_signature_bytes=signature_size,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parents[2])
    p.add_argument("--cometbft", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--accounts", choices=["legacy", "hybrid"], default="legacy")
    p.add_argument("--validators", choices=["ed25519", "ml_dsa_65"], default="ed25519")
    p.add_argument("--operations", type=int, default=1000)
    p.add_argument("--wallets", type=int, default=32)
    p.add_argument("--rate", type=int, default=100)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument(
        "--check-migration",
        action="store_true",
        help="exercise v1 enrollment and retirement before load",
    )
    p.add_argument("--propose-timeout-ms", type=int, default=1000)
    p.add_argument("--base-port", type=int, default=40650)
    args = p.parse_args()
    if (
        not 1 <= args.wallets <= args.operations
        or min(args.rate, args.timeout, args.propose_timeout_ms) <= 0
    ):
        p.error("expected positive rate, timeout and 1 <= wallets <= operations")
    if args.check_migration and args.accounts != "legacy":
        p.error("--check-migration uses a legacy account control network")
    args.cometbft = args.cometbft.resolve()
    provenance = identity(args.workspace, args.cometbft)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    wallets, records, recipient, txs, signing_s, signing_cpu_s = prepare(
        args.accounts, args.wallets, args.operations, strict=args.validators == "ml_dsa_65"
    )
    migrating = None
    if args.check_migration:
        from xian_py.wallet import Wallet

        migrating = Wallet()
        wallets.append(migrating)
    host_load = os.getloadavg()
    initial_cpu = resource.getrusage(resource.RUSAGE_CHILDREN)
    with network(
        args.workspace,
        args.cometbft,
        args.validators,
        wallets,
        records,
        args.base_port,
        args.output,
        enroll=args.check_migration,
        propose_timeout_ms=args.propose_timeout_ms,
    ) as processes:
        result = asyncio.run(measure(args, processes, txs, recipient, migrating))
    child_cpu = resource.getrusage(resource.RUSAGE_CHILDREN)
    report = dict(
        provenance=provenance,
        accounts=args.accounts,
        validators=args.validators,
        node_count=NODES,
        wallets=args.wallets,
        target_tps=args.rate,
        proposal_timeout_ms=args.propose_timeout_ms,
        fee_mode="paid_metered",
        signing_s=signing_s,
        signing_cpu_s=signing_cpu_s,
        host_load_before_start=host_load,
        host_load_after_stop=os.getloadavg(),
        node_lifecycle_cpu_s=(
            child_cpu.ru_utime + child_cpu.ru_stime - initial_cpu.ru_utime - initial_cpu.ru_stime
        ),
        drain_after_last_submission_s=result["elapsed_s"] - result["submission_span_s"],
        mean_json_bytes=statistics.mean(len(tx.json_bytes) for tx in txs),
        mean_block_tx_bytes=statistics.mean(len(tx.submitted_bytes) for tx in txs),
        **result,
    )
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "blocks"}))


if __name__ == "__main__":
    main()
