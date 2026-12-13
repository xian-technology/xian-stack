"""Malachite runtime adapter for the shared five-validator E2E suite."""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

import aiohttp
from localnet_chain_checks import (
    STACK,
    agreement,
    command,
    height,
    query,
    require,
    rpc,
    wait_height,
)
from localnet_e2e_phases import phase_names
from localnet_e2e_support import E2EError
from localnet_malachite_runtime import NativePostgres, NativeRuntime, configure_apps
from malachite_localnet import (
    FOUNDER_KEY,
    GENESIS,
    VALIDATOR_KEY,
    Localnet,
    find_binary,
    release_binary,
    require_available_ports,
)
from xian.node_setup import write_json
from xian_py.wallet import Wallet

VALIDATORS = 5
NATIVE_PHASES = {
    "00-bootstrap",
    "01-health",
    "02-ed25519-genesis",
    "02-block-cadence",
    "09-bds-chain-continuity",
    "09-bds-catchup",
    "10-retrieval-surfaces",
    "14-logging",
    "15-native-xian-matrict",
    "17-chaos-convergence",
    "19-crash-recovery",
    "20-quorum-recovery",
    "21-observer-catchup",
    "21-fresh-node-sync",
    "23-committed-nonce",
    "25-block-limits",
    "26-replay-determinism",
}
COMETBFT_SCENARIOS = {
    "02-block-cadence": "stale/positive unbond and CometBFT-specific block policies",
    "09-bds-catchup": "secondary PostgreSQL rebuild and CometBFT history reindex",
    "21-fresh-node-sync": "CometBFT signed full-store archive and evidence-retention rehearsals",
    "26-replay-determinism": "CometBFT block corpus replay on ARM64 and x86-64",
}


def native_phase_inventory(suite, *, intentkit_enabled):
    coverage = {
        name: {"kind": "native" if name in NATIVE_PHASES else "shared"}
        for name in phase_names(suite)
    }
    for name in coverage.keys() & COMETBFT_SCENARIOS.keys():
        coverage[name]["cometbft_scenario"] = COMETBFT_SCENARIOS[name]
    if "03-intentkit-x402" in coverage and not intentkit_enabled:
        coverage["03-intentkit-x402"] = {
            "kind": "optional",
            "reason": "the external IntentKit scenario requires --intentkit-x402",
        }
    return coverage


class MalachiteE2EMixin:
    """Use isolated native runtimes while retaining shared application assertions."""

    async def run(self):
        require(
            self.args.bootstrap, "Malachite E2E owns a disposable network and requires bootstrap"
        )
        require(self.args.resume_dir is None, "Malachite E2E does not accept --resume-dir")
        require(self.args.start_phase == "00-bootstrap", "Malachite E2E starts from fresh genesis")
        require(self.args.nodes == VALIDATORS, "Malachite E2E requires exactly five validators")
        require(
            0 <= self.args.bds_node_index < VALIDATORS, "BDS node index is outside the topology"
        )
        require(
            self.args.genesis_network == "local",
            "Malachite E2E starts with the local genesis bundle",
        )
        self.phase_inventory = native_phase_inventory(
            self.args.suite, intentkit_enabled=self.args.intentkit_x402
        )
        self.native = None
        self.database = None
        self.network_path = self.output_dir / "network.json"
        try:
            with tempfile.TemporaryDirectory(prefix="xian-mal-e2e-", dir="/tmp") as directory:
                self.socket_home = Path(directory)
                try:
                    return await super().run()
                finally:
                    await self._close_runtime()
        except Exception:
            summary = await self.finalize_summary()
            summary["ok"] = False
            write_json(self.output_dir / "summary.json", summary, overwrite=True)
            raise

    async def _close_runtime(self):
        try:
            if self.native is not None:
                await self.native.close()
        finally:
            if self.database is not None:
                await self.database.close()

    async def finalize_summary(self):
        return {
            **await super().finalize_summary(),
            "engine": "malachite",
            "phase_inventory": self.phase_inventory,
        }

    async def run_phase(self, name, fn):
        async def run_required():
            details = await fn()
            if details.get("skipped") and self.phase_inventory[name]["kind"] != "optional":
                raise E2EError(
                    f"required Malachite phase {name} did not run: {details.get('reason')}"
                )
            return details

        return await super().run_phase(name, run_required)

    def workload_interpreter(self):
        return [sys.executable]

    def governance_wallets_for_funding(self, count):
        return self.validator_wallets[:count]

    async def bootstrap(self, _session):
        abci = STACK.parent / "xian-abci"
        default_node = release_binary(abci, cargo_cwd=STACK)
        if self.args.build and self.args.malachite_node_bin is None:
            await command(
                "cargo",
                "build",
                "--locked",
                "--release",
                "--manifest-path",
                abci / "malachite-node/Cargo.toml",
                timeout=900,
            )
        node_bin = find_binary(self.args.malachite_node_bin, default_node, "xian-malachite")
        app_bin = find_binary(
            self.args.malachite_app_bin, Path(sys.executable).with_name("xian-abci"), "xian-abci"
        )
        home = self.output_dir / "malachite"
        await command(
            sys.executable,
            STACK / "scripts/backend.py",
            "malachite-localnet-init",
            "--home",
            home,
            "--nodes",
            VALIDATORS,
            "--port-offset",
            self.args.port_offset,
            "--chain-id",
            "xian-malachite-e2e",
            timeout=240,
        )
        network = Localnet.load(home)
        require_available_ports(network)
        password_file = self.socket_home / "database-password"
        with open(
            password_file,
            "x",
            encoding="utf-8",
            opener=lambda name, flags: os.open(name, flags, 0o600),
        ) as stream:
            stream.write(secrets.token_hex(24) + "\n")
        self.database = NativePostgres(
            password_file, os.environ.get("XIAN_POSTGRES_IMAGE", "postgres:18.7")
        )
        await self.database.start()
        configure_apps(
            network,
            database=self.database,
            bds_index=self.args.bds_node_index,
            log_level=self.args.log_level,
        )
        self.native = NativeRuntime(network, app_bin, node_bin, self.socket_home)
        await self.native.links.start(network)
        await self.native.start_nodes(network.nodes)
        self.use_native_network(network)
        return {"engine": "malachite", "chain_id": network.chain_id, "validators": len(self.nodes)}

    def use_native_network(self, network):
        self.founder_wallet = Wallet(private_key=(network.home / FOUNDER_KEY).read_text().strip())
        self.validator_wallets = [
            Wallet(private_key=(network.node_home(node) / VALIDATOR_KEY).read_text().strip())
            for node in network.nodes
        ]
        entries = []
        for node, signer in zip(network.nodes, self.validator_wallets, strict=True):
            entries.append(
                {
                    "moniker": node.name,
                    "node_id": node.peer_id,
                    "host_rpc_port": node.rpc_port,
                    "host_p2p_port": node.p2p_port,
                    "host_metrics_port": 0,
                    "abci_container": "",
                    "cometbft_container": "",
                    "account_public_key": signer.public_key,
                    "account_private_key": signer.private_key,
                    "bds_enabled": self.args.bds_node_index == node.index,
                }
            )
        self.network = {
            "engine": "malachite",
            "chain_id": network.chain_id,
            "genesis_network": "local",
            "founder_key": self.founder_wallet.private_key,
            "nodes": entries,
        }
        write_json(self.network_path, self.network, private=True)
        self.read_network_nodes()

    def genesis_path(self, _node):
        return self.native.network.home / GENESIS

    @property
    def app_home(self):
        return self.native.network.home

    def patch_directory(self, node):
        native_node = self.native.network.nodes[node.index]
        return self.native.network.node_home(native_node) / "app/config/state-patches"

    def peer_partition(self, isolated):
        return self.native.links.partition(isolated)

    async def health_phase(self, session):
        from localnet_health_checks import healthy_network

        await self.await_validator_heights(session, 1)
        return await healthy_network(
            self, session, json.loads(self.genesis_path(None).read_bytes())
        )

    async def await_validator_heights(self, session, target):
        return await asyncio.gather(
            *(
                wait_height(session, node, target, timeout=self.args.rpc_timeout_seconds)
                for node in self.nodes
            )
        )

    async def collect_node_report_snapshot(self, *, timeout_seconds=None):
        async with asyncio.timeout(timeout_seconds or self.args.rpc_timeout_seconds):
            async with aiohttp.ClientSession() as session:
                consensus = await agreement(session, self.nodes, window=self.args.app_hash_window)
                return {"ok": True, "engine": "malachite", "consensus": consensus}

    async def stop_node_runtime(self, node):
        await self.native.stop_node(self.native.network.nodes[node.index])
        return {"node": node.moniker, "stopped": True}

    async def stop_patch_peer_consensus(self, service):
        await asyncio.gather(
            *(self.stop_node_runtime(node) for node in self.nodes if node != service)
        )

    async def start_node_runtime(self, session, node, *, target_height=None):
        await self.native.start_nodes([self.native.network.nodes[node.index]])
        ready = await wait_height(
            session, node, target_height or 1, timeout=self.args.rpc_timeout_seconds
        )
        return {"node": node.moniker, "ready_height": ready}

    async def _stop_validators(self, session):
        previous = await asyncio.gather(
            *(height(session, node) for node in self.nodes), return_exceptions=True
        )
        await asyncio.gather(*(self.stop_node_runtime(node) for node in self.nodes))
        return max((value for value in previous if isinstance(value, int)), default=0)

    async def _resume_validators(self, session, target):
        await self.native.start_nodes(self.native.network.nodes)
        await self.await_validator_heights(session, max(1, target))

    async def restart_localnet_and_wait_ready(
        self, session, *, timeout_seconds=None, require_additional_block=True
    ):
        previous = await self._stop_validators(session)
        await self._resume_validators(session, previous + int(require_additional_block))
        return [{"result": await rpc(session, node, "status")} for node in self.nodes]

    async def matrict_phase(self, session):
        from localnet_malachite_matrict import qualify
        from localnet_matrict import POOL

        async def verify_disabled(node):
            enabled, pool = await asyncio.gather(
                query(session, node, "/get/__runtime_features.matrict"),
                query(session, node, f"/get/{POOL}.note_count"),
            )
            require(not enabled and pool is None, f"{node.moniker}: default privacy pool active")

        await asyncio.gather(*(verify_disabled(node) for node in self.nodes))

        # Reserve one adjacent port triplet for the main chain's observer.
        block = VALIDATORS * 3
        main_end = self.native.network.nodes[-1].mempool_port
        delta = block + 3 if main_end + block + 3 <= 65535 else -block
        args = argparse.Namespace(
            home=self.output_dir / "private-malachite",
            port_offset=self.args.port_offset + delta,
            node_bin=self.native.node_bin,
            xian_js_dir=self.args.xian_js_dir,
            wallet_cli_python=None,
        )
        # The private scenario owns another five validators. Its supervisor
        # stops them before returning. On failure the outer run cleans up.
        previous = await self._stop_validators(session)
        report = await asyncio.to_thread(lambda: asyncio.run(qualify(args)))
        await self._resume_validators(session, previous + 1)
        return {"default_off": True, **report}

    async def block_cadence_phase(self, session):
        from localnet_rng_checks import timestamp_nanoseconds

        start = min(await asyncio.gather(*(height(session, node) for node in self.nodes)))
        await self.await_validator_heights(session, start + 5)
        first = (await rpc(session, self.nodes[0], "block", height=start))["block"]["header"]
        prior = timestamp_nanoseconds(first["time"])
        samples = []
        for h in range(start + 1, start + 6):
            block = (await rpc(session, self.nodes[0], "block", height=h))["block"]
            now = timestamp_nanoseconds(block["header"]["time"])
            require(now > prior, f"native committed clock regressed at {h}")
            require(not block["data"]["txs"], "idle height unexpectedly included a transaction")
            samples.append({"height": h, "delta_nanos": now - prior})
            prior = now
        return {"idle_headers": samples, "consensus": await agreement(session, self.nodes)}

    @contextlib.asynccontextmanager
    async def bds_outage(self):
        await self.database.stop()
        try:
            yield
        finally:
            await self.database.restart()

    async def bds_catchup_phase(self, session):
        catchup = await self.bds_chain_continuity_phase(session)
        # Seed more than one page of committed keys for the following retrieval checks.
        claims = [
            await self._send_retrieval_trigger(session, self.founder_wallet) for _ in range(2)
        ]
        return {**catchup, "indexed_claims": claims}

    def bds_database_container(self):
        return self.database.container

    async def retrieval_phase(self, session):
        surfaces = await super().retrieval_phase(session)
        checkpoint = min(await asyncio.gather(*(height(session, node) for node in self.nodes))) - 1
        cursor = max(0, checkpoint - 1)
        page = await rpc(session, self.nodes[0], "committed_blocks", after_height=cursor, limit=1)
        require(int(page["next_after_height"]) == checkpoint, "committed feed skipped a height")
        [entry] = page["blocks"]
        header = (await rpc(session, self.nodes[0], "commit", height=checkpoint))["signed_header"]
        successor = (await rpc(session, self.nodes[0], "block", height=checkpoint + 1))["block"][
            "header"
        ]
        require(
            header["commit"]["block_id"] == entry["block_id"], "native feed returned wrong block ID"
        )
        require(
            successor["last_block_id"] == entry["block_id"],
            "successor does not identify feed block",
        )
        require(
            bytes.fromhex(successor["app_hash"])
            == base64.b64decode(entry["block_results"]["app_hash"], validate=True),
            "successor does not commit recovered app hash",
        )
        require(
            bool(base64.b64decode(header["commit"]["malachite"]["certificate"], validate=True)),
            "missing native certificate",
        )
        return {
            **surfaces,
            "native_certificate": {
                "checkpoint": checkpoint,
                "block_id": entry["block_id"],
            },
        }

    async def logging_phase(self, session):
        observed = {}
        for node in self.nodes:
            path = self.app_home / node.moniker
            app = (path / "app.log").read_text()
            native = (path / "node.log").read_text()
            require(
                "starting Xian Malachite node" in native,
                f"{node.moniker}: no native startup record",
            )
            require(bool(app), f"{node.moniker}: no application startup records")
            observed[node.moniker] = {"app_bytes": len(app), "node_bytes": len(native)}
        return {**await super().logging_phase(session), "native_startup_logs": observed}

    async def crash_recovery_phase(self, session):
        from localnet_malachite_recovery import crash_recovery

        return await crash_recovery(self, session)

    async def observer_catchup_phase(self, session):
        from localnet_malachite_recovery import sync_observer

        return await sync_observer(self, session, "native-catchup-observer")

    async def fresh_node_phase(self, session):
        return await self.observer_catchup_phase(session)

    async def block_limits_phase(self, session):
        from localnet_execution_checks import limits_workload

        genesis = json.loads(self.genesis_path(None).read_bytes())
        raw_max = int(genesis["consensus_params"]["block"]["max_bytes"])
        max_block = min(raw_max, 8 * 1024 * 1024) if raw_max > 0 else 8 * 1024 * 1024
        return await limits_workload(self, session, max_block=max_block, max_tx=4 * 1024 * 1024)

    async def replay_corpus_phase(self, session):
        from localnet_malachite_recovery import check_certified_snapshot, replay_checkpoint

        replay = await replay_checkpoint(self, session)
        return {**replay, "certified_snapshot": await check_certified_snapshot(self, session)}
