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
from localnet_malachite_runtime import NativePostgres, NativeRuntime, configure_apps
from malachite_localnet import (
    CRATE_BINARIES,
    FOUNDER_KEY,
    GENESIS,
    VALIDATOR_KEY,
    Localnet,
    find_binary,
    release_binary,
    reserve_ports,
)
from xian.node_setup import write_json
from xian_py.wallet import Wallet

VALIDATORS = 5


class MalachiteE2EMixin:
    """Use isolated native runtimes while retaining shared application assertions."""

    async def run(self):
        require(self.args.nodes == VALIDATORS, "Malachite E2E requires exactly five validators")
        require(
            0 <= self.args.bds_node_index < VALIDATORS, "BDS node index is outside the topology"
        )
        require(
            self.args.genesis_network == "local",
            "Malachite E2E starts with the local genesis bundle",
        )
        self.native = None
        self.database = None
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

    def workload_interpreter(self):
        return [sys.executable]

    def governance_wallets_for_funding(self, count):
        return self.validator_wallets[:count]

    def phases(self):
        from localnet_e2e_phases import phase_names

        return phase_names(self.args.suite)

    async def rust_binary(self, crate, given):
        """The given executable of an xian-abci crate, or its release build."""
        abci = STACK.parent / "xian-abci"
        if self.args.build and given is None:
            manifest = abci / crate / "Cargo.toml"
            build = ("cargo", "build", "--locked", "--release", "--manifest-path", manifest)
            await command(*build, timeout=1800)
        return find_binary(
            given, release_binary(abci, cargo_cwd=STACK, crate=crate), CRATE_BINARIES[crate]
        )

    async def bootstrap(self, _session):
        node_bin = await self.rust_binary("malachite-node", self.args.malachite_node_bin)
        if "26-native-app-replay" in self.phases():
            self.native_app_bin = await self.rust_binary(
                "native-app", self.args.malachite_native_app_bin
            )
        app_bin = find_binary(
            self.args.malachite_app_bin, Path(sys.executable).with_name("xian-abci"), "xian-abci"
        )
        home = self.output_dir / "malachite"
        from malachite_localnet import GenesisProfile
        from malachite_localnet_init import initialize, rpc_ports
        from xian_py.account_master import account_backup_from_master, create_account_master
        from xian_py.hybrid import HybridWallet

        chain = "xian-malachite-e2e"
        # Disposable registered payers coexist with the suite's Ed25519 validators.
        self.permit_buyers = {}
        phases = self.phases()
        for label, phase in (
            ("allowance", "03-contract-orchestration"),
            ("x402", "03-x402-exact"),
        ):
            if phase not in phases:
                continue
            active = account_backup_from_master(
                create_account_master(chain, policy_version=1), "active"
            )
            self.permit_buyers[label] = HybridWallet(active)
        await asyncio.to_thread(
            initialize,
            home,
            chain,
            rpc_ports(VALIDATORS, self.args.port_offset),
            Path(os.environ.get("XIAN_CONFIGS_DIR", STACK.parent / "xian-configs")),
            GenesisProfile.STANDARD,
            permit_records={w.public_key: w.public_record for w in self.permit_buyers.values()},
        )
        network = Localnet.load(home)
        password_file = self.socket_home / "database-password"
        with open(
            password_file,
            "x",
            encoding="utf-8",
            opener=lambda name, flags: os.open(name, flags, 0o600),
        ) as stream:
            stream.write(secrets.token_hex(24) + "\n")
        self.database = NativePostgres(
            password_file, os.environ.get("XIAN_POSTGRES_IMAGE", "docker.io/library/postgres:18.7")
        )
        self.native = NativeRuntime(network, app_bin, node_bin, self.socket_home)
        # Both PostgreSQL and peer proxies ask the OS for ephemeral ports.
        # Hold the planned listeners until all those assignments are final.
        with reserve_ports(network, extra_ports=self.extra_ports()):
            await self.database.start()
            await self.native.links.start(network)
        configure_apps(
            network,
            database=self.database,
            bds_index=self.args.bds_node_index,
            log_level=self.args.log_level,
        )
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
                wait_height(
                    session,
                    node,
                    target,
                    timeout=self.args.rpc_timeout_seconds,
                    check_running=self.native.check_children,
                )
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

    def auxiliary_shift(self):
        # The observer takes the three ports immediately after the main validators.
        block = VALIDATORS * 3
        main_end = self.native.network.nodes[-1].mempool_port
        return block + 3 if main_end + block + 3 <= 65535 else -block

    def auxiliary_port_offset(self):
        return self.args.port_offset + self.auxiliary_shift()

    def extra_ports(self):
        if self.args.suite not in {"core", "full", "upgrade", "intentkit-x402"}:
            return ()
        network = self.native.network
        start = network.nodes[0].rpc_port + self.auxiliary_shift()
        return (*network.observer_ports(), *range(start, start + VALIDATORS * 3))

    @contextlib.asynccontextmanager
    async def strict_intentkit_network(self):
        """Keep the standard suite's registered payers out of the provisioning test."""
        from malachite_localnet import GenesisProfile, start, stop
        from malachite_localnet_init import initialize, rpc_ports

        home = self.socket_home / "intentkit"
        await asyncio.to_thread(
            initialize,
            home,
            "xian-intentkit-e2e",
            rpc_ports(VALIDATORS, self.auxiliary_port_offset()),
            Path(os.environ.get("XIAN_CONFIGS_DIR", STACK.parent / "xian-configs")),
            GenesisProfile.STRICT,
        )
        network = Localnet.load(home)
        try:
            await asyncio.to_thread(
                start,
                network,
                app_bin=self.native.app_bin,
                node_bin=self.native.node_bin,
                timeout_seconds=self.args.rpc_timeout_seconds,
            )
            yield network
        finally:
            await asyncio.to_thread(stop, network)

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

        args = argparse.Namespace(
            home=self.output_dir / "private-malachite",
            port_offset=self.auxiliary_port_offset(),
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

    def bds_database_container(self):
        return self.database.container

    async def retrieval_phase(self, session):
        # Seed more than one page of committed keys for the following retrieval checks.
        claims = [
            await self._send_retrieval_trigger(session, self.founder_wallet) for _ in range(2)
        ]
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
            "indexed_claims": claims,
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

    async def block_limits_phase(self, session):
        from localnet_execution_checks import limits_workload

        genesis = json.loads(self.genesis_path(None).read_bytes())
        raw_max = int(genesis["consensus_params"]["block"]["max_bytes"])
        max_block = min(raw_max, 8 * 1024 * 1024) if raw_max > 0 else 8 * 1024 * 1024
        return await limits_workload(self, session, max_block=max_block, max_tx=4 * 1024 * 1024)

    async def replay_checkpoint_phase(self, session):
        from localnet_malachite_recovery import check_certified_snapshot, replay_checkpoint

        replay = await replay_checkpoint(self, session)
        return {**replay, "certified_snapshot": await check_certified_snapshot(self, session)}

    async def native_app_replay_phase(self, session):
        from localnet_malachite_recovery import replay_with_native_app

        return await replay_with_native_app(self, session, self.native_app_bin)

    async def protocol_upgrade_phase(self, session):
        from localnet_protocol_upgrade import protocol_upgrade

        return await protocol_upgrade(self, session, self.auxiliary_port_offset())

    async def live_pruning_phase(self, session):
        from localnet_pruning import live_pruning

        return await live_pruning(self, session, self.auxiliary_port_offset())
