"""Exercise a real private transfer, wallet recovery and node restart on Malachite."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

import aiohttp
from localnet_matrict import (
    ATOMS,
    NODES,
    POOL,
    SUITE,
    Ledger,
    Owner,
    enabled,
    require,
    require_balance,
    verify_final_state,
    verify_genesis_pool_commitment,
)
from xian_py.account_master import account_backup_from_master, create_account_master
from xian_py.hybrid import HybridWallet
from xian_runtime_types.encoding import decode

ROOT = Path(__file__).resolve().parents[1]
WALLET_CLI_HISTORY = """
import asyncio
import json
import sys
from xian_wallet_cli.chain import Rpc
from xian_wallet_cli.domain import Network
from xian_wallet_cli.matrict_history import finalized_history

async def main():
    request = json.load(sys.stdin)
    network = Network(chain_id=request['chain_id'], first_block_hash=request['first_block_hash'])
    node = Rpc(request['url'], expected=network)
    await node.identity()
    print(json.dumps(await finalized_history(node, network)))

asyncio.run(main())
"""


class MalachiteRPC:
    def __init__(self, client: aiohttp.ClientSession, urls: list[str]):
        self.client = client
        self.urls = urls
        self.node_count = len(urls)

    async def request(self, method, params=None, node=0):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        async with self.client.post(self.urls[node], json=request) as response:
            data = await response.json()
        require("result" in data, f"validator {node} rejected {method}: {data.get('error')}")
        return data["result"]

    async def height(self, node):
        status = await self.request("status", node=node)
        return int(status["sync_info"]["latest_block_height"])

    async def all_reach(self, target):
        async with asyncio.timeout(90):
            while True:
                heights = await asyncio.gather(*(self.height(i) for i in range(self.node_count)))
                if min(heights) >= target:
                    return
                await asyncio.sleep(0.1)


async def malachite_checkpoint_at(rpc, height, node):
    parent, child = await asyncio.gather(
        rpc.request("commit", {"height": str(height)}, node),
        rpc.request("block", {"height": str(height + 1)}, node),
    )
    signed = parent["signed_header"]
    commit = signed["commit"]
    block_id = commit["block_id"]["hash"]
    successor = child["block"]["header"]
    certificate = base64.b64decode(commit["malachite"]["certificate"], validate=True)
    require(certificate, "Malachite did not provide a committed certificate")
    require(
        parent["canonical"] is True
        and int(signed["header"]["height"]) == int(commit["height"]) == height
        and int(successor["height"]) == height + 1
        and successor["last_block_id"]["hash"] == block_id,
        "Malachite checkpoint and successor disagree",
    )
    return successor["app_hash"], block_id


async def verify_validator_suite(rpc, genesis):
    require(
        genesis["consensus_params"]["validator"]["pub_key_types"] == [SUITE],
        "private localnet genesis did not select ML-DSA-65",
    )
    expected = {entry["address"]: entry["pub_key"] for entry in genesis["validators"]}
    for node in range(rpc.node_count):
        result = await rpc.request("validators", {"height": "1"}, node)
        actual = {entry["address"]: entry["pub_key"] for entry in result["validators"]}
        require(actual == expected, f"validator {node} returned a different consensus key set")


def backend(home: Path, action: str, *args: str | Path) -> dict:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/backend.py"),
            "malachite-localnet-" + action,
            "--home",
            str(home),
            *map(str, args),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    require(result.returncode == 0, f"{action} failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def private_wallet_command(js_dir: Path) -> list[str]:
    node = shutil.which("node")
    client = js_dir / "packages/client"
    wallet = client / "bin/xian-matrict-wallet.mjs"
    require(node and wallet.is_file(), f"native XIAN wallet requires Node.js and {wallet}")
    require(
        (client / "dist/matrict/index.js").is_file(),
        "build the sibling xian-js types and client workspaces before running the qualification",
    )
    return [node, str(wallet)]


async def wallet_cli_recovery(python, ledger, owner):
    starting_block = await ledger.rpc.request("block", {"height": "1"})
    request = {
        "chain_id": ledger.chain_id,
        "first_block_hash": starting_block["block_id"]["hash"],
        "url": ledger.rpc.urls[0],
    }
    result = await asyncio.to_thread(
        subprocess.run,
        [python, "-c", WALLET_CLI_HISTORY],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        timeout=45,
    )
    require(result.returncode == 0, f"wallet CLI history failed: {result.stderr.strip()}")
    scope, history = json.loads(result.stdout)
    require(scope == owner.scope, "wallet CLI resolved another private pool")
    await require_balance(owner, history, ATOMS)
    return {
        "height": history["height"],
        "block_id": history["block_hash"],
        "notes": len(history["notes"]),
        "serials": len(history["spent"]),
        "recovered_atoms": ATOMS,
    }


def create_owners(command, home, chain_id, pool_id):
    directory = home / "wallets"
    directory.mkdir(mode=0o700)
    scope = {"chain_id": chain_id, "pool": POOL, "pool_id": pool_id}
    return [Owner(command, scope, directory, name) for name in ("sender", "recipient", "next")]


async def qualify(args):
    command = private_wallet_command(args.xian_js_dir)
    initialized = backend(
        args.home,
        "init",
        "--nodes",
        str(NODES),
        "--genesis-profile",
        "matrict",
        "--port-offset",
        str(args.port_offset),
    )
    home = Path(initialized["home"])
    chain_id = initialized["chain_id"]
    genesis = decode(Path(initialized["genesis_file"]).read_bytes())
    app_state = {row["key"]: row["value"] for row in genesis["abci_genesis"]["genesis"]}
    pool_id = app_state["__matrict_pool_id"]
    genesis_root = verify_genesis_pool_commitment(genesis, pool_id)
    master = json.loads(Path(initialized["founder_account_file"]).read_bytes())
    founder = HybridWallet(account_backup_from_master(master, "active"))
    owners = create_owners(command, home, chain_id, pool_id)
    destination = create_account_master(chain_id, policy_version=2)["sender"]
    start_args = () if args.node_bin is None else ("--node-bin", args.node_bin)
    timeout = aiohttp.ClientTimeout(total=45)
    try:
        started = backend(home, "start", *start_args)
        urls = [node["rpc_url"] for node in started["nodes"]]
        async with aiohttp.ClientSession(timeout=timeout) as session:
            rpc = MalachiteRPC(session, urls)
            await verify_validator_suite(rpc, genesis)
            ledger = Ledger(rpc, founder, chain_id, checkpoint_at=malachite_checkpoint_at)
            funded = await enabled(ledger, owners, destination, wallet_rpc_url=urls[0])

        stopped = backend(home, "stop")
        require(not stopped["running"], "failed to stop the funded private localnet")
        restarted = backend(home, "start", *start_args)
        # A new session cannot reuse connections from the prior process lifetime.
        async with aiohttp.ClientSession(timeout=timeout) as session:
            rpc = MalachiteRPC(session, urls)
            ledger.rpc = rpc
            await rpc.all_reach(max(node["height"] for node in restarted["nodes"]) + 1)
            checkpoint = await ledger.checkpoint(funded.final["height"])
            require(
                checkpoint["app_hash"] == funded.final["app_hash"]
                and checkpoint["block_id"] == funded.final["block_id"],
                "private checkpoint changed on restart",
            )
            # Re-sign the original record at the next nonce so it reaches the pool.
            height = await ledger.send(
                funded.payment, ok=False, expected_error="AssertionError('Note already spent.')"
            )
            final, _ = await verify_final_state(
                ledger, height, pool_id, destination, funded.start_balance, funded.payout_before
            )
            require(
                final["ledger_sha256"] == funded.final["ledger_sha256"],
                "rejected spend changed private history",
            )
            report = {
                "engine": "malachite",
                "validators": len(urls),
                "consensus_suite": SUITE,
                "genesis_commitment": genesis_root,
                "final_state": final,
                "restart_checkpoint": checkpoint,
                "receipts": ledger.receipts,
            }
            if args.wallet_cli_python is not None:
                report["wallet_cli_recovery"] = await wallet_cli_recovery(
                    args.wallet_cli_python, ledger, owners[1]
                )
            return report
    finally:
        backend(home, "stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--port-offset", type=int, default=-9_700)
    parser.add_argument("--node-bin", type=Path)
    parser.add_argument("--xian-js-dir", type=Path, default=ROOT.parent / "xian-js")
    parser.add_argument("--wallet-cli-python", type=Path)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(qualify(args)), sort_keys=True, indent=2))
