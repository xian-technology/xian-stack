"""Durability, archive and full-node sync assertions on real native processes."""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from localnet_chain_checks import (
    PROBE_SOURCE,
    agreement,
    broadcast,
    command,
    deploy,
    height,
    prepared,
    query,
    receipt,
    require,
    rpc,
    wait_height,
    wallet,
)
from malachite_localnet import GENESIS, LOOPBACK, NETWORK_KEY
from malachite_localnet_supervisor import stop_processes


async def crash_recovery(runner, session):
    contract = await deploy(runner, session, "native-crash", PROBE_SOURCE)
    signer = wallet(runner, "native-crash-signer")
    await runner.fund_wallets(session, [signer], amount=3000)
    node = runner.nodes[-1]
    native_node = runner.native.network.nodes[node.index]
    arm = runner.app_home / node.moniker / "e2e-fault.json"
    hit = arm.with_suffix(".hit.json")
    runner.native.fault_dir[native_node] = arm
    await runner.restart_node_runtime(session, node)
    checks = []
    try:
        for nonce, stage in enumerate(("before_persist", "after_persist", "before_response")):
            hit.unlink(missing_ok=True)
            key = f"{contract}.counts:{stage}"
            arm.write_text(json.dumps({"key": key, "value": 1, "stage": stage}), encoding="utf-8")
            tx = prepared(runner, signer, nonce, contract, "bump", {"key": stage})
            await broadcast(session, runner.nodes[0], tx)
            committed = await receipt(session, runner.nodes[0], tx)
            async with asyncio.timeout(30):
                while runner.native.apps[native_node].poll() is None:
                    await asyncio.sleep(0.1)
            require(hit.is_file(), f"application exited without reaching commit boundary {stage}")
            require(json.loads(hit.read_bytes())["stage"] == stage, "wrong commit boundary fired")
            await runner.restart_node_runtime(session, node, target_height=int(committed["height"]))
            anchor = await agreement(session, runner.nodes)
            values = await asyncio.gather(*(query(session, n, f"/get/{key}") for n in runner.nodes))
            require(
                values == [1] * len(runner.nodes), "recovery lost or repeated the application write"
            )
            for peer in runner.nodes:
                observed = await receipt(session, peer, tx)
                require(
                    observed == committed, "replayed native receipt changed after a process crash"
                )
                require(
                    await query(session, peer, f"/get/__n.{signer.public_key}:") == nonce,
                    "recovery changed the committed nonce",
                )
            checks.append(
                {
                    "stage": stage,
                    "transaction": tx.tx_hash,
                    "height": committed["height"],
                    "anchor": anchor,
                }
            )
    finally:
        arm.unlink(missing_ok=True)
        runner.native.fault_dir.pop(native_node)
        await runner.restart_node_runtime(session, node)
    return {"contract": contract, "boundaries": checks}


@dataclass(frozen=True)
class Observer:
    home: Path
    socket: Path
    rpc_port: int
    moniker: str

    @property
    def rpc_url(self) -> str:
        return f"http://{LOOPBACK}:{self.rpc_port}"

    @property
    def config(self) -> Path:
        return self.home / "node.json"


def launch(observer: Observer, role, *args):
    with (observer.home / f"{role}.log").open("ab") as log:
        return subprocess.Popen(
            args, cwd=observer.home, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT
        )


async def start_application(runner, observer):
    observer.socket.unlink(missing_ok=True)
    process = launch(
        observer,
        "app",
        runner.native.app_bin,
        "--malachite-home",
        observer.home / "app",
        "--socket",
        observer.socket,
    )
    try:
        async with asyncio.timeout(15):
            while not observer.socket.is_socket():
                require(
                    process.poll() is None, "observer application exited before opening its socket"
                )
                await asyncio.sleep(0.1)
        return process
    except BaseException:
        await asyncio.to_thread(stop_processes, [process])
        raise


async def make_observer(runner, label):
    port = runner.native.network.nodes[-1].rpc_port + 3
    require(port + 2 <= 65535, "five-node E2E needs three additional ports for the replica")
    observer = Observer(
        runner.output_dir / label, runner.socket_home / f"{label}.sock", port, label
    )
    config_dir = observer.home / "app/config"
    config_dir.mkdir(mode=0o700, parents=True)
    (config_dir / GENESIS).symlink_to(runner.genesis_path(None))
    # Replay re-applies governed patches from the verified local bundle files.
    bundles = runner.patch_directory(runner.nodes[0])
    if bundles.is_dir():
        shutil.copytree(bundles, config_dir / "state-patches")
    key = observer.home / NETWORK_KEY
    await command(runner.native.node_bin, "keygen", "--output", key)
    settings = {
        "genesis_path": str(runner.genesis_path(None)),
        "data_dir": str(observer.home / "consensus"),
        "abci_addr": str(observer.socket),
        "rpc_addr": f"{LOOPBACK}:{port}",
        "p2p_addr": f"/ip4/{LOOPBACK}/tcp/{port + 1}",
        "mempool_addr": f"{LOOPBACK}:{port + 2}",
        "peers": [node.peer_addr for node in runner.native.network.nodes],
        "mempool_peers": [node.mempool_addr for node in runner.native.network.nodes],
        "network_key": str(key),
        "moniker": label,
    }
    observer.config.write_text(json.dumps(settings), encoding="utf-8")
    return observer


async def check_observer(runner, session, observer, target):
    started = await wait_height(session, observer, target, timeout=runner.args.rpc_timeout_seconds)
    status = await rpc(session, observer, "status")
    require(
        not (status.get("validator_info") or {}).get("address"),
        "fresh replica started in a signing role",
    )
    h = min(started, await height(session, runner.nodes[0]))
    expected, actual = await asyncio.gather(
        rpc(session, runner.nodes[0], "block", height=h),
        rpc(session, observer, "block", height=h),
    )
    require(expected == actual, "replica block disagreed with a live validator")
    receipts = await asyncio.gather(
        rpc(session, runner.nodes[0], "block_results", height=h),
        rpc(session, observer, "block_results", height=h),
    )
    require(receipts[0] == receipts[1], "replica block results disagreed with a live validator")
    return {"height": h, "block_id": actual["block_id"], "app_hash": receipts[1]["app_hash"]}


async def sync_observer(runner, session, label):
    observer = await make_observer(runner, label)
    target = await height(session, runner.nodes[0]) + 2
    app = await start_application(runner, observer)
    node = launch(observer, "node", runner.native.node_bin, "--config", observer.config)
    try:
        return await check_observer(runner, session, observer, target)
    finally:
        await asyncio.to_thread(stop_processes, [node, app])


async def export_checkpoint(runner, session, path):
    donor = runner.nodes[-1]
    await runner.stop_node_runtime(donor)
    try:
        config = runner.socket_home / f"{donor.moniker}.json"
        exported = json.loads(
            await command(
                runner.native.node_bin,
                "--config",
                config,
                "checkpoint-export",
                "--output",
                path,
                timeout=180,
            )
        )
    finally:
        await runner.start_node_runtime(session, donor)
    return exported


async def restore_checkpoint(runner, observer, archive, expected):
    app = await start_application(runner, observer)
    try:
        args = [
            runner.native.node_bin,
            "--config",
            observer.config,
            "checkpoint-restore",
            "--archive",
            archive,
            "--height",
            expected["height"],
            "--block-hash",
            expected["block_hash"],
            "--app-hash",
            expected["app_hash"],
        ]
        # Fail before touching replica state when the independently supplied digest is wrong.
        wrong_digest = ("1" if expected["sha256"].startswith("0") else "0") + expected["sha256"][1:]
        rejected = await asyncio.to_thread(
            subprocess.run,
            list(map(str, [*args, "--sha256", wrong_digest])),
            capture_output=True,
            text=True,
            timeout=30,
        )
        require(
            rejected.returncode != 0 and "SHA-256" in rejected.stderr,
            "archive import accepted a mismatched digest",
        )
        restored = json.loads(await command(*args, "--sha256", expected["sha256"], timeout=300))
        require(restored == expected, "replica replay disagreed with the pinned checkpoint")
    finally:
        await asyncio.to_thread(stop_processes, [app])


async def replay_checkpoint(runner, session):
    archive = runner.output_dir / "native-checkpoint.bin"
    observer = await make_observer(runner, "native-replayed-observer")
    expected = await export_checkpoint(runner, session, archive)
    await restore_checkpoint(runner, observer, archive, expected)
    app = await start_application(runner, observer)
    node = launch(observer, "node", runner.native.node_bin, "--config", observer.config)
    try:
        target = max(expected["height"] + 1, await height(session, runner.nodes[0]))
        proof = await check_observer(runner, session, observer, target)
        result = await rpc(session, observer, "block_results", height=expected["height"])
        require(
            base64.b64decode(result["app_hash"]).hex() == expected["app_hash"].lower(),
            "historical result root changed after replica catch-up",
        )
        return {"checkpoint": expected, "followed": proof, "bad_digest_rejected": True}
    finally:
        await asyncio.to_thread(stop_processes, [node, app])
