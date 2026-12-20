"""Qualify native XIAN private payments on five disposable, paid validators."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import aiohttp
from account_benchmark import LocalnetRPC, commit_vote_size
from account_benchmark_network import fixture_genesis, genesis_network, stop_process
from localnet_e2e_support import E2EError, decode_state_response
from release_manifest import cometbft_build_id, load_manifest
from xian_py.account_master import MasterAccountTransitionDraft
from xian_py.hybrid import HybridWallet
from xian_py.transaction import create_tx, prepare_transaction

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
POOL = "con_native_shielded_pool"
NODES = 5
ATOMS = 100_000_000
SUITE = "ml_dsa_65"


def require(condition, message):
    if not condition:
        raise E2EError(message)


async def wallet_request(command, request):
    op = request["op"]
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(180):
            output, _ = await proc.communicate(json.dumps(request).encode())
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    try:
        response = json.loads(output)
    except ValueError:
        raise E2EError(f"wallet {op}: invalid output (exit {proc.returncode})") from None
    require(proc.returncode == 0 and response.get("ok"), f"wallet {op}: {response.get('error')}")
    return response


class Owner:
    """Each operation starts a clean SDK process and opens only an encrypted backup."""

    def __init__(self, command, scope, directory, name):
        self.command = command
        self.scope = scope
        self.path = directory / f"{name}.json"
        self.password = secrets.token_urlsafe(32)

    async def act(self, op, **arguments):
        request = dict(version=1, op=op, scope=self.scope, password=self.password, **arguments)
        if op != "create":
            request["backup"] = json.loads(self.path.read_bytes())
        response = await wallet_request(self.command, request)
        if "backup" in response:
            next_file = self.path.with_suffix(".new")
            next_file.write_text(json.dumps(response["backup"]))
            os.replace(next_file, self.path)
        return response

    async def prepare(self, op, amount, **data):
        response = await self.act(op, amount=str(amount), **data)
        tx = response["transaction"]
        function = {"deposit": "deposit", "transfer": "pay", "withdraw": "withdraw"}[op]
        require(
            tx["contract"] == POOL
            and tx["function"] == function
            and set(tx["kwargs"]) == {"record"},
            f"wallet prepared an unexpected {op} transaction",
        )
        return tx


async def comet_checkpoint_at(rpc, height, node):
    # Header H+1 carries the state root and last commit for execution through H.
    block = (await rpc.request("block", {"height": str(height + 1)}, node))["block"]
    commit = block["last_commit"]
    commit_vote_size(commit["signatures"], SUITE, rpc.node_count)
    return block["header"]["app_hash"], commit["block_id"]["hash"]


def receipt_matches(receipt, result):
    execution = result["tx_result"]
    data = json.loads(base64.b64decode(execution["data"]))
    return (
        int(result["height"]) == receipt["height"]
        and int(execution["code"]) == receipt["code"]
        and result["hash"] == receipt["hash"]
        and hashlib.sha256(base64.b64decode(result["tx"], validate=True)).hexdigest()
        == receipt["hash"].lower()
        and data["chi_used"] == receipt["chi"]
        and ("expected_error" not in receipt or data["result"] == receipt["expected_error"])
    )


class Ledger:
    def __init__(self, rpc, sponsor, chain_id, *, checkpoint_at=comet_checkpoint_at):
        self.rpc = rpc
        self.sponsor = sponsor
        self.chain_id = chain_id
        self.checkpoint_at = checkpoint_at
        self.nonce = 0
        self.receipts = []

    async def state(self, key, node=0):
        result = await self.rpc.request("abci_query", {"path": "/get/" + key}, node)
        return decode_state_response(result["response"])

    async def atoms(self, address, node=0):
        value = await self.state("currency.balances:" + address, node)
        from decimal import Decimal

        return int(Decimal(str(value or 0)) * ATOMS)

    async def send(self, tx, *, ok=True, expected_error=None):
        payload = dict(
            sender=self.sponsor.public_key,
            chain_id=self.chain_id,
            nonce=self.nonce,
            chi_supplied=200000,
            **tx,
        )
        prepared = prepare_transaction(create_tx(payload, self.sponsor))
        result = await self.rpc.request(
            "broadcast_tx_commit", {"tx": base64.b64encode(prepared.submitted_bytes).decode()}
        )
        require(
            int(result["check_tx"]["code"]) == 0,
            f"CheckTx refused {tx['function']}: {result['check_tx']['log']}",
        )
        tx_result = result["tx_result"]
        execution = json.loads(base64.b64decode(tx_result["data"])) if tx_result.get("data") else {}
        require(
            (int(tx_result["code"]) == 0) == ok,
            f"unexpected {tx['function']} result at {result['height']} ({result['hash']}): "
            + str(execution.get("result") or tx_result["log"])[:300],
        )
        require(
            result["hash"].lower() == prepared.tx_hash.lower(),
            "submitted hash differs from receipt",
        )
        chi = int(execution["chi_used"])
        require(chi > 0, f"{tx['function']} was not metered")
        height = int(result["height"])
        self.nonce += 1
        self.receipts.append(
            dict(
                contract=tx["contract"],
                function=tx["function"],
                wire_bytes=len(prepared.submitted_bytes),
                height=height,
                hash=result["hash"],
                code=int(tx_result["code"]),
                chi=chi,
            )
        )
        if expected_error is not None:
            self.receipts[-1]["expected_error"] = expected_error
        return height

    async def history(self, node=0):
        height = await self.rpc.height(node)
        block_hash = (await self.rpc.request("block", {"height": str(height)}, node))["block_id"][
            "hash"
        ]
        count, serial_count = await asyncio.gather(
            self.state(POOL + ".note_count", node), self.state(POOL + ".serial_count", node)
        )

        async def row(index):
            note, delivery = await asyncio.gather(
                self.state(f"{POOL}.notes:{index}", node),
                self.state(f"{POOL}.deliveries:{index}", node),
            )
            return {"note": note, "delivery": delivery}

        notes = []
        for start in range(0, count, 12):
            notes.extend(
                await asyncio.gather(*(row(i) for i in range(start, min(count, start + 12))))
            )
        spent = await asyncio.gather(
            *(self.state(f"{POOL}.serial_index:{i}", node) for i in range(serial_count))
        )
        require(len(set(spent)) == len(spent), "ledger has duplicate serials")
        membership = await asyncio.gather(
            *(self.state(f"{POOL}.serials:{serial}", node) for serial in spent)
        )
        require(
            all(value is True for value in membership), "serial index disagrees with membership"
        )
        return {"height": height, "block_hash": block_hash.lower(), "notes": notes, "spent": spent}

    async def checkpoint(self, height):
        """Header H+1 carries the state root for execution through H."""
        await self.rpc.all_reach(height + 1)
        validators = range(self.rpc.node_count)
        proofs = await asyncio.gather(
            *(self.checkpoint_at(self.rpc, height, node) for node in validators)
        )
        roots = {root for root, _ in proofs}
        ids = {block_id for _, block_id in proofs}
        require(
            len(ids) == len(roots) == 1 and all(roots), "validators disagree at finalized height"
        )
        # Check inclusion and finalized execution of every receipt on every validator.
        for receipt in self.receipts:
            results = await asyncio.gather(
                *(
                    self.rpc.request(
                        "tx", {"hash": base64.b64encode(bytes.fromhex(receipt["hash"])).decode()}, n
                    )
                    for n in validators
                )
            )
            require(
                all(receipt_matches(receipt, result) for result in results),
                "validator receipt mismatch",
            )
        return {"height": height, "app_hash": roots.pop(), "block_id": ids.pop()}


async def require_balance(owner, history, atoms):
    result = await owner.act("sync", history=history)
    require(
        int(result["balance"]) == atoms,
        f"restored {owner.path.stem} balance differs from {atoms} atoms",
    )


@dataclass(frozen=True)
class FundedPool:
    final: dict
    payment: dict
    start_balance: int
    payout_before: int


async def enabled(ledger, owners, destination, *, wallet_rpc_url):
    alice, bob, carol = owners
    for owner in owners:
        await owner.act("create")
    # Preserve the owner's original recovery material before receiving an invoice or payment.
    recovery = bob.path.read_bytes()
    start_balance = await ledger.atoms(ledger.sponsor.public_key)
    payout_before = await ledger.atoms(destination)
    first = await ledger.rpc.request("block", {"height": "1"})
    trust = {
        "mode": "trusted_validating_node",
        "first_block_hash": first["block_id"]["hash"].lower(),
    }

    async def committed_history():
        response = await wallet_request(
            alice.command,
            {
                "version": 1,
                "op": "history",
                "scope": alice.scope,
                "rpc_url": wallet_rpc_url,
                "trust": trust,
            },
        )
        return response["history"]

    history = await fund_ring(ledger, alice, committed_history)
    invoice = (await bob.act("invoice"))["invoice"]
    payment = await alice.prepare("transfer", 6 * ATOMS, recipient=invoice, history=history)
    await ledger.send(payment)
    # Destroy working wallet state and use the authenticated pre-invoice backup in a new process.
    bob.path.unlink()
    bob.path.write_bytes(recovery)
    await bob.act("restore")
    history = await committed_history()
    await require_balance(bob, history, 6 * ATOMS)
    await require_balance(alice, history, 0)
    await ledger.send(
        await bob.prepare(
            "transfer",
            2 * ATOMS,
            recipient=(await carol.act("invoice"))["invoice"],
            history=history,
        )
    )
    history = await committed_history()
    await require_balance(carol, history, 2 * ATOMS)
    await require_balance(bob, history, 4 * ATOMS)
    # A private change note needs another owned input for the two-input withdrawal.
    await ledger.send(await bob.prepare("deposit", 0, history=history))
    history = await committed_history()
    final_height = await ledger.send(
        await bob.prepare("withdraw", 3 * ATOMS, recipient=destination, history=history)
    )
    final, history = await verify_final_state(
        ledger, final_height, alice.scope["pool_id"], destination, start_balance, payout_before
    )
    await require_balance(bob, history, ATOMS)
    await require_balance(carol, history, 2 * ATOMS)
    return FundedPool(final, payment, start_balance, payout_before)


async def fund_ring(ledger, alice, committed_history):
    await ledger.send(
        dict(contract="currency", function="approve", kwargs=dict(to=POOL, amount=55))
    )
    # All 50 independent wallets can prepare a deposit against the same finalized
    # empty ledger. The contract checks each key against live committed state.
    opening = await committed_history()
    require(not opening["notes"] and not opening["spent"], "funding requires a fresh pool")
    for i in range(49):
        cover = Owner(alice.command, alice.scope, alice.path.parent, f"cover-{i}")
        await cover.act("create")
        await ledger.send(await cover.prepare("deposit", ATOMS, history=opening))
    await ledger.send(await alice.prepare("deposit", 6 * ATOMS, history=opening))
    history = await committed_history()
    require(
        len(history["notes"]) == 100 and len({n["note"] for n in history["notes"]}) == 100,
        "expected exactly 50 distinct, genuinely funded two-note pairs",
    )
    require(await ledger.atoms(POOL) == 55 * ATOMS, "funding did not reach escrow")
    await require_balance(alice, history, 6 * ATOMS)
    return history


async def verify_final_state(ledger, height, pool_id, destination, start_balance, payout_before):
    final = await ledger.checkpoint(height)
    hashes = set()
    for node in range(ledger.rpc.node_count):
        require(
            await ledger.state("__runtime_features.matrict", node) is True
            and await ledger.state("__matrict_pool_id", node) == pool_id,
            "validator used a different pool or feature policy",
        )
        history = await ledger.history(node)
        require(
            len(history["notes"]) == 107 and len(history["spent"]) == 6,
            "incorrect final note/serial counts",
        )
        require(
            history["notes"][-1]["delivery"]["output_index"] == 1,
            "withdrawal paid a private payout twice",
        )
        hashes.add(
            hashlib.sha256(
                json.dumps(
                    [history["notes"], history["spent"]], sort_keys=True, separators=(",", ":")
                ).encode()
            ).hexdigest()
        )
        require(
            await ledger.state(POOL + ".escrow_atoms", node) == 52 * ATOMS
            and await ledger.atoms(POOL, node) == 52 * ATOMS,
            "escrow conservation failed",
        )
        require(
            await ledger.atoms(destination, node) - payout_before == 3 * ATOMS,
            "public payout differs from withdrawal",
        )
        chi_rate = await ledger.state("chi_cost.S:value", node)
        fee_atoms = sum(r["chi"] for r in ledger.receipts) * ATOMS // int(chi_rate)
        require(
            start_balance - await ledger.atoms(ledger.sponsor.public_key, node)
            == 55 * ATOMS + fee_atoms,
            "sponsor transfer and fee debits do not reconcile",
        )
    require(len(hashes) == 1, "validators disagree on notes, deliveries or serials")
    return final | {
        "escrow_atoms": 52 * ATOMS,
        "beneficiary_delta_atoms": 3 * ATOMS,
        "notes": 107,
        "serials": 6,
        "ledger_sha256": hashes.pop(),
    }, history


async def disabled(ledger, owner):
    await owner.act("create")
    height = await ledger.rpc.height(0)
    block = await ledger.rpc.request("block", {"height": str(height)})
    history = {
        "height": height,
        "block_hash": block["block_id"]["hash"].lower(),
        "notes": [],
        "spent": [],
    }
    tx = await owner.prepare("deposit", ATOMS, history=history)
    await ledger.send(tx, ok=False)
    height = await ledger.send(
        dict(contract="con_shielded_note_token", function="deposit", kwargs=tx["kwargs"]), ok=False
    )
    checkpoint = await ledger.checkpoint(height)
    for node in range(NODES):
        require(
            not await ledger.state("__runtime_features.matrict", node),
            "default profile enabled MatRiCT",
        )
        for contract in (POOL, "con_shielded_note_token"):
            for key in ("__source__", "__xian_ir_v1__"):
                require(
                    await ledger.state(f"{contract}.{key}", node) is None,
                    f"default genesis deployed {contract}",
                )
        require(
            await ledger.state(POOL + ".note_count", node) is None
            and await ledger.atoms(POOL, node) == 0,
            "disabled pool mutated state",
        )
    return checkpoint | {"receipts": ledger.receipts}


def verify_genesis_pool_commitment(genesis, pool_id):
    from xian.state_root import StateRootCache

    state = {row["key"]: row["value"] for row in genesis["abci_genesis"]["genesis"]}
    require(state["__matrict_pool_id"] == pool_id, "genesis did not bind the chosen pool")
    root = StateRootCache(state.items()).root_hash.hex()
    require(root == genesis["app_hash"], "genesis app hash differs from recomputed state")
    # Change one bit of the pool identity while holding all other genesis values fixed.
    state["__matrict_pool_id"] = (int(pool_id, 16) ^ 1).to_bytes(32, "big").hex()
    other_root = StateRootCache(state.items()).root_hash.hex()
    require(other_root != root, "pool identity is missing from the app hash")
    return {"app_hash": root, "different_pool_app_hash": other_root}


async def restore_funded_snapshot(ledger, directory, pool_id, genesis):
    from contracting.storage.driver import Driver
    from xian.services.state_snapshot import StateSnapshotManager
    from xian.state_root import compute_driver_state_root

    # Stop only the fifth validator, keeping four live peers to authenticate its checkpoint.
    rpc = ledger.rpc
    app, comet = rpc.processes[-2:]
    stop_process(comet)
    stop_process(app)
    peers = LocalnetRPC(rpc.client, rpc.base_port, rpc.processes[:-2], node_count=NODES - 1)
    source = StateSnapshotManager(storage_home=directory / "node-4/xian", chain_id=ledger.chain_id)
    archive = source.export_snapshot()
    height = archive["height"]
    await peers.all_reach(height + 1)
    headers = await asyncio.gather(
        *(peers.request("block", {"height": str(height + 1)}, i) for i in range(NODES - 1))
    )
    roots = {h["block"]["header"]["app_hash"].lower() for h in headers}
    require(len(roots) == 1, "live peers disagree on snapshot checkpoint")
    for block in headers:
        commit_vote_size(block["block"]["last_commit"]["signatures"], SUITE, NODES)
    root = roots.pop()
    require(archive["app_hash"].lower() == root, "exported store differs from live checkpoint")
    restored = directory / "restored-xian"
    target = StateSnapshotManager(
        storage_home=restored, chain_id=ledger.chain_id, reference_genesis=genesis
    )
    target.import_snapshot_archive(
        Path(archive["output_path"]), expected_height=height, expected_app_hash_hex=root
    )
    with Driver(storage_home=restored, vm_profile="xian_vm_v2") as driver:
        require(
            compute_driver_state_root(driver).hex() == root
            and driver.get("__matrict_pool_id") == pool_id
            and driver.get(POOL + ".note_count") == 107
            and driver.get(POOL + ".serial_count") == 6
            and driver.get(POOL + ".escrow_atoms") == 52 * ATOMS,
            "restored private ledger differs from the authenticated funded store",
        )
    return {"height": height, "app_hash": root, "confirming_peers": len(headers)}


async def run_matrict_networks(output_dir, port_offset=0):
    """Run off and on genesis through the same verified Comet release and paid node."""
    node = shutil.which("node")
    wallet = WORKSPACE / "xian-js/packages/client/bin/xian-matrict-wallet.mjs"
    require(node and wallet.is_file(), f"the native XIAN wallet requires Node.js and {wallet}")
    wasm = Path(
        os.environ.get("XIAN_MATRICT_WASM", wallet.parent.parent / "assets/xian_matrict_n50.wasm")
    )
    require(wasm.is_file(), f"build the wallet WASM at {wasm}")
    directory = Path(os.environ.get("XIAN_COMET_TOOLS_DIR", ROOT / ".artifacts/comet-bin"))
    binary = directory / "cometbft"
    require(
        binary.is_file() and (directory / "xian-validator-key").is_file(),
        "build the host tools using python scripts/build_comet_tools.py",
    )
    build = load_manifest(ROOT / "release-manifest.cometbft.json")["build"]
    version = subprocess.check_output([binary, "version"], text=True).strip()
    require(
        version.partition("+")[2] == cometbft_build_id(build),
        "local Comet version differs from the stack release",
    )
    base_port = 42180 + port_offset
    require(1024 <= base_port <= 65525, "MatRiCT localnet port range out of bounds")
    report = {"validators": NODES, "funded_pairs": 50}
    # Keep key material and node homes separate from the exportable result tree.
    previous_path = os.environ.get("PATH", "")
    os.environ["PATH"] = str(directory) + os.pathsep + previous_path
    try:
        for active in (False, True):
            chain_id = "xian-matrict-local-" + secrets.token_hex(8)
            draft = MasterAccountTransitionDraft.create(chain_id, policy_version=2)
            sponsor = HybridWallet(draft.active)
            pool_id = secrets.token_hex(32)
            genesis, validators = fixture_genesis(
                WORKSPACE,
                SUITE,
                [sponsor],
                {sponsor.public_key: sponsor.public_record},
                node_count=NODES,
                wallet_funding=1_000_000,
                chain_id=chain_id,
                network_name="local-matrict" if active else "local",
                pool_id=pool_id if active else None,
            )
            with tempfile.TemporaryDirectory(prefix="xian-matrict-") as tmp:
                private = Path(tmp)
                scope = dict(chain_id=chain_id, pool=POOL, pool_id=pool_id)
                owners = [
                    Owner([node, str(wallet)], scope, private, name)
                    for name in ("sender", "recipient", "next")
                ]
                with genesis_network(
                    binary, genesis, validators, base_port, private, simulation_enabled=True
                ) as processes:
                    async with aiohttp.ClientSession() as session:
                        rpc = LocalnetRPC(session, base_port, processes, node_count=NODES)
                        await rpc.all_reach(2)
                        ledger = Ledger(rpc, sponsor, chain_id)
                        if active:
                            report["genesis_commitment"] = verify_genesis_pool_commitment(
                                genesis, pool_id
                            )
                            destination = MasterAccountTransitionDraft.create(
                                chain_id, policy_version=2
                            ).active["sender"]
                            funded = await enabled(
                                ledger,
                                owners,
                                destination,
                                wallet_rpc_url=f"http://127.0.0.1:{base_port + 1}",
                            )
                            report["final_state"] = funded.final
                            report["receipts"] = ledger.receipts
                            report["funded_snapshot"] = await restore_funded_snapshot(
                                ledger, private, pool_id, genesis
                            )
                        else:
                            report["default_off"] = await disabled(ledger, owners[0])
    finally:
        os.environ["PATH"] = previous_path
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    (Path(output_dir) / "matrict-receipts.json").write_text(
        json.dumps(report, sort_keys=True, indent=2) + "\n"
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--port-offset", type=int, default=0)
    args = parser.parse_args()
    asyncio.run(run_matrict_networks(args.output_dir, args.port_offset))
