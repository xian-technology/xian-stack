"""Durability, archive and full-node sync assertions on real native processes."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import shutil
import subprocess
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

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
    require_observer,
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
    return {
        "contract": contract,
        "boundaries": checks,
        "power_loss": await power_loss(runner, session),
    }


async def power_loss(runner, session):
    """Every process of every validator dies at the same moment. Nobody is left to sync from."""
    native = runner.native
    tip = max([await height(session, node) for node in runner.nodes])
    kept = await rpc(session, runner.nodes[0], "block", height=tip)
    for process in (*native.nodes.values(), *native.apps.values()):
        process.kill()
    await asyncio.gather(*(runner.stop_node_runtime(node) for node in runner.nodes))
    await native.start_nodes(native.network.nodes)
    for node in runner.nodes:
        await wait_height(session, node, tip + 3)
        block = await rpc(session, node, "block", height=tip)
        require(block["block_id"] == kept["block_id"], f"{node.moniker}: lost block {tip}")
    return {"height": tip, "anchor": await agreement(session, runner.nodes)}


@dataclass(frozen=True)
class Observer:
    home: Path
    socket: Path
    rpc_port: int
    moniker: str
    app: tuple[str | Path, ...]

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
    process = launch(observer, "app", *observer.app)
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
    home, socket = runner.output_dir / label, runner.socket_home / f"{label}.sock"
    config_dir = home / "app/config"
    config_dir.mkdir(mode=0o700, parents=True)
    (config_dir / GENESIS).symlink_to(runner.genesis_path(None))
    copy_patch_bundles(runner, config_dir)
    app = (runner.native.app_bin, "--malachite-home", home / "app", "--socket", socket)
    return await configure_observer(runner, label, socket, app)


async def make_native_app_observer(runner, label, app_bin):
    """An observer whose application is the Python-free xian-replay."""
    (runner.output_dir / label).mkdir(mode=0o700)
    # The app opens its socket in its own home, whose path has to stay short.
    app_home = runner.socket_home / label
    await command(app_bin, "init", runner.genesis_path(None), app_home)
    copy_patch_bundles(runner, app_home / "config")
    return await configure_observer(
        runner, label, app_home / "replay.sock", (app_bin, "serve", app_home)
    )


def copy_patch_bundles(runner, config_dir):
    # Replay re-applies governed patches from the verified local bundle files.
    bundles = runner.patch_directory(runner.nodes[0])
    if bundles.is_dir():
        shutil.copytree(bundles, config_dir / "state-patches", dirs_exist_ok=True)


async def configure_observer(runner, label, socket, app):
    port, p2p, mempool = runner.native.network.observer_ports()
    observer = Observer(runner.output_dir / label, socket, port, label, app)
    key = observer.home / NETWORK_KEY
    await command(runner.native.node_bin, "keygen", "--output", key)
    settings = {
        "genesis_path": str(runner.genesis_path(None)),
        "data_dir": str(observer.home / "consensus"),
        "abci_addr": str(observer.socket),
        "rpc_addr": f"{LOOPBACK}:{port}",
        "p2p_addr": f"/ip4/{LOOPBACK}/tcp/{p2p}",
        "mempool_addr": f"{LOOPBACK}:{mempool}",
        "peers": [node.peer_addr for node in runner.native.network.nodes],
        "mempool_peers": [node.mempool_addr for node in runner.native.network.nodes],
        "network_key": str(key),
        "moniker": label,
    }
    observer.config.write_text(json.dumps(settings), encoding="utf-8")
    return observer


async def check_observer(runner, session, observer, target):
    started = await wait_height(session, observer, target, timeout=runner.args.rpc_timeout_seconds)
    require_observer(await rpc(session, observer, "status"))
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
    return await sync_to_tip(runner, session, await make_observer(runner, label))


async def replay_with_native_app(runner, session, app_bin):
    """Execute the whole history of the Python validators once more in the native app.

    Every header commits the state and results of the block before it, so the
    replay stops at the first block the two applications disagree on."""
    observer = await make_native_app_observer(runner, "native-app-observer", app_bin)
    return await sync_to_tip(runner, session, observer)


async def sync_to_tip(runner, session, observer):
    target = await height(session, runner.nodes[0]) + 2
    return await follow_observer(runner, session, observer, target)


async def follow_observer(runner, session, observer, target):
    async with running_observer(runner, observer):
        return await check_observer(runner, session, observer, target)


@asynccontextmanager
async def running_observer(runner, observer):
    app = await start_application(runner, observer)
    try:
        node = launch(observer, "node", runner.native.node_bin, "--config", observer.config)
        try:
            yield
        finally:
            await asyncio.to_thread(stop_processes, [node])
    finally:
        await asyncio.to_thread(stop_processes, [app])


async def export_checkpoint(runner, session, path):
    donor = runner.nodes[-1]
    config = runner.socket_home / f"{donor.moniker}.json"
    node = [runner.native.node_bin, "--config", config]
    await runner.stop_node_runtime(donor)
    try:
        store = json.loads(await command(*node, "inspect-store"))
        if store["pending"]:
            # Startup finishes an interrupted decision. Isolate the donor so no new
            # block can arrive between recovery and the second stop.
            async with runner.peer_partition([donor]):
                try:
                    await runner.start_node_runtime(
                        session, donor, target_height=store["height"] + 1
                    )
                finally:
                    await runner.stop_node_runtime(donor)
            store = json.loads(await command(*node, "inspect-store"))
            require(not store["pending"], "checkpoint donor still has a pending decision")
        exported = json.loads(
            await command(*node, "checkpoint-export", "--output", path, timeout=180)
        )
        for field in ("chain_id", "height", "block_hash", "app_hash"):
            require(exported[field] == store[field], f"checkpoint disagrees with donor {field}")
        return exported
    finally:
        await runner.start_node_runtime(session, donor)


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
    async with running_observer(runner, observer):
        target = max(expected["height"] + 1, await height(session, runner.nodes[0]))
        proof = await check_observer(runner, session, observer, target)
        result = await rpc(session, observer, "block_results", height=expected["height"])
        require(
            base64.b64decode(result["app_hash"]).hex() == expected["app_hash"].lower(),
            "historical result root changed after replica catch-up",
        )
        return {"checkpoint": expected, "followed": proof, "bad_digest_rejected": True}


async def snapshot_with_successor(runner, session, donor, archive):
    witness = runner.nodes[-1]
    lmdb = donor.home / "app/xian/lmdb"
    point = json.loads(await command(runner.native.app_bin, "--inspect-malachite-lmdb", lmdb))
    await wait_height(session, witness, int(point["height"]) + 1)
    proof = archive.with_suffix(".witness")
    wrong_proof = archive.with_suffix(".wrong-height.witness")
    witness_command = [
        runner.native.node_bin,
        "--config",
        runner.socket_home / f"{witness.moniker}.json",
        "snapshot-witness",
    ]
    await runner.stop_node_runtime(witness)
    try:
        await command(*witness_command, "--snapshot-height", point["height"], "--output", proof)
        await command(
            *witness_command,
            "--snapshot-height",
            point["height"] - 1,
            "--output",
            wrong_proof,
        )
    finally:
        await runner.start_node_runtime(session, witness)
    export = [
        runner.native.node_bin,
        "--config",
        donor.config,
        "snapshot-export",
        "--app-home",
        donor.home / "app",
        "--app-bin",
        runner.native.app_bin,
        "--output",
        archive,
    ]
    await reject_recovery_command(
        [*export, "--witness", wrong_proof], "different genesis or height"
    )
    require(not archive.exists(), "invalid witness produced a snapshot archive")
    return json.loads(await command(*export, "--witness", proof, timeout=180))


def damaged_application_copy(archive, target, donor):
    # The uncompressed application image is the final file in the bundle.
    size = (donor.home / "app/xian/lmdb/data.mdb").stat().st_size
    shutil.copyfile(archive, target)
    with target.open("r+b") as bundle:
        bundle.seek(-size, 2)
        bundle.write(bytes(min(size, 64 * 1024)))
        bundle.seek(0)
        return hashlib.file_digest(bundle, "sha256").hexdigest()


async def reject_recovery_command(args, error):
    rejected = await asyncio.to_thread(
        subprocess.run,
        list(map(str, args)),
        capture_output=True,
        text=True,
        timeout=120,
    )
    require(
        rejected.returncode != 0 and error in rejected.stderr,
        f"recovery rejection did not report {error!r}: {rejected.stderr}",
    )


async def check_pruning_guard(runner, observer, checkpoint):
    floor = int(checkpoint["earliest_height"])
    require(int(checkpoint["height"]) > floor, "pruning probe needs retained history")
    prune = [runner.native.node_bin, "--config", observer.config, "prune-history", "--retain-from"]
    await reject_recovery_command([*prune, floor + 1], "--archive-confirmed")
    app = await start_application(runner, observer)
    try:
        await reject_recovery_command(
            [*prune, floor + 1, "--archive-confirmed"], "inside the live evidence window"
        )
    finally:
        await asyncio.to_thread(stop_processes, [app])
    # Each maintenance command owns the app connection and closes it on exit.
    app = await start_application(runner, observer)
    try:
        result = json.loads(await command(*prune, floor, "--archive-confirmed", timeout=60))
        require(
            result["earliest_height"] == floor and result["pruned_blocks"] == 0,
            "the idempotent prune changed the restored history floor",
        )
        return {"earliest_height": floor, "live_window_protected": True, "archive_required": True}
    finally:
        await asyncio.to_thread(stop_processes, [app])


async def prepare_snapshot_donor(runner, session, target):
    donor = await make_observer(runner, "native-snapshot-donor")
    followed = await follow_observer(runner, session, donor, target)
    # Stopping during catch-up can interrupt a commit. Restart the disposable
    # donor without peers to finish recovery without starting another block.
    settings = json.loads(donor.config.read_bytes())
    settings.update(peers=[], mempool_peers=[])
    donor.config.write_text(json.dumps(settings), encoding="utf-8")
    await follow_observer(runner, session, donor, followed["height"])
    return donor


async def check_certified_snapshot(runner, session):
    source = runner.nodes[0]
    signer = wallet(runner, "snapshot-payer")
    recipient = wallet(runner, "snapshot-recipient").public_key
    await runner.fund_wallets(session, [signer], amount=3000)
    payment = prepared(runner, signer, 0, "currency", "transfer", {"amount": 1, "to": recipient})
    await broadcast(session, source, payment)
    paid = await receipt(session, source, payment)

    donor = await prepare_snapshot_donor(runner, session, int(paid["height"]) + 1)
    archive = runner.output_dir / "native-state-snapshot.bin"
    checkpoint = await snapshot_with_successor(runner, session, donor, archive)
    restored = await make_observer(runner, "native-snapshot-observer")
    identities = await asyncio.gather(
        *(
            command(runner.native.node_bin, "--config", peer.config, "check-config")
            for peer in (donor, restored)
        )
    )
    require(
        len({json.loads(identity)["peer_id"] for identity in identities}) == 2,
        "snapshot donor and recipient need independent networking keys",
    )
    args = [
        runner.native.node_bin,
        "--config",
        restored.config,
        "snapshot-restore",
        "--app-home",
        restored.home / "app",
        "--app-bin",
        runner.native.app_bin,
        "--height",
        checkpoint["height"],
        "--block-hash",
        checkpoint["block_hash"],
        "--app-hash",
        checkpoint["app_hash"],
    ]
    trusted = checkpoint["sha256"]
    wrong = ("1" if trusted.startswith("0") else "0") + trusted[1:]
    await reject_recovery_command([*args, "--archive", archive, "--sha256", wrong], "SHA-256")
    damaged = runner.output_dir / "damaged-state-snapshot.bin"
    try:
        damaged_digest = await asyncio.to_thread(damaged_application_copy, archive, damaged, donor)
        await reject_recovery_command(
            [*args, "--archive", damaged, "--sha256", damaged_digest], "Xian rejected snapshot LMDB"
        )
    finally:
        damaged.unlink(missing_ok=True)
    require(
        not (restored.home / "app/xian/lmdb/data.mdb").exists()
        and not (restored.home / "consensus/chain.redb").exists(),
        "a rejected snapshot installed files into the replica",
    )
    restore = [*args, "--archive", archive, "--sha256", trusted]
    started = monotonic()
    verified = json.loads(await command(*restore, timeout=300))
    restore_seconds = monotonic() - started
    require(verified == checkpoint, "installed snapshot differs from the trusted checkpoint")
    require(
        json.loads(await command(*restore, timeout=300)) == checkpoint,
        "retrying the same snapshot changed the installed checkpoint",
    )
    pruning = await check_pruning_guard(runner, restored, checkpoint)
    async with running_observer(runner, restored):
        follow = await check_observer(runner, session, restored, int(checkpoint["height"]) + 1)
        historical = await receipt(session, restored, payment, timeout=15)
        require(historical == paid, "snapshot lost or changed a paid historical receipt")
        result = await rpc(session, restored, "block_results", height=checkpoint["height"])
        status = await rpc(session, restored, "status")
        require(
            int(status["sync_info"]["earliest_block_height"]) == pruning["earliest_height"],
            "replica reopened with a different retention floor",
        )
        require(
            base64.b64decode(result["app_hash"]).hex() == checkpoint["app_hash"],
            "installed checkpoint root changed after rejoining",
        )
    return {
        "checkpoint": checkpoint,
        "followed": follow,
        "paid_tx": payment.tx_hash,
        "restore_seconds": restore_seconds,
        "pruning": pruning,
        "bad_digest_rejected": True,
        "damaged_application_rejected": True,
        "wrong_witness_rejected": True,
    }
