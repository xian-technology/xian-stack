"""Disposable native processes and peer links for the five-node E2E harness."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from localnet_chain_checks import command, require
from localnet_e2e_support import E2EError
from malachite_localnet import LOOPBACK, Localnet, Node
from malachite_localnet_supervisor import Supervisor, stop_processes
from xian.node_setup import (
    AppLoggingOptions,
    BdsOptions,
    MetricsOptions,
    NodeConfigOptions,
    render_node_configs,
    write_toml,
)


async def copy_stream(source, target):
    while payload := await source.read(64 * 1024):
        target.write(payload)
        await target.drain()


@dataclass
class PeerLink:
    destination: int
    enabled: bool = True
    writers: set[asyncio.StreamWriter] = field(default_factory=set)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if not enabled:
            for writer in self.writers:
                writer.close()

    async def accept(self, client_reader, client_writer) -> None:
        remote_writer = None
        self.writers.add(client_writer)
        try:
            if not self.enabled:
                return
            remote_reader, remote_writer = await asyncio.open_connection(LOOPBACK, self.destination)
            if not self.enabled:
                return
            self.writers.add(remote_writer)
            tasks = [
                asyncio.create_task(copy_stream(client_reader, remote_writer)),
                asyncio.create_task(copy_stream(remote_reader, client_writer)),
            ]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except OSError:
            pass
        finally:
            for writer in (client_writer, remote_writer):
                if writer is not None:
                    self.writers.discard(writer)
                    writer.close()
                    with contextlib.suppress(OSError):
                        await writer.wait_closed()


class PeerLinks:
    """One independent route per source, destination and native protocol."""

    def __init__(self) -> None:
        self.routes: dict[tuple[int, int, str], tuple[PeerLink, asyncio.Server]] = {}

    async def start(self, network: Localnet) -> None:
        for source in network.nodes:
            for peer in network.nodes:
                if source == peer:
                    continue
                for kind, destination in (
                    ("consensus", peer.p2p_port),
                    ("mempool", peer.mempool_port),
                ):
                    link = PeerLink(destination)
                    server = await asyncio.start_server(link.accept, LOOPBACK, 0)
                    self.routes[source.index, peer.index, kind] = (link, server)

    def port(self, source: Node, peer: Node, kind: str) -> int:
        _, server = self.routes[source.index, peer.index, kind]
        return server.sockets[0].getsockname()[1]

    @contextlib.asynccontextmanager
    async def partition(self, isolated):
        subset = {node.index for node in isolated}
        crossing = [
            link for (a, b, _), (link, _) in self.routes.items() if (a in subset) != (b in subset)
        ]
        require(bool(crossing), "test partition must disconnect at least one peer link")
        for link in crossing:
            link.set_enabled(False)
        try:
            yield
        finally:
            for link in crossing:
                link.set_enabled(True)

    async def close(self) -> None:
        for link, server in self.routes.values():
            link.set_enabled(False)
            server.close()
        for _, server in self.routes.values():
            await server.wait_closed()


class NativeRuntime(Supervisor):
    def __init__(self, network, app_bin, node_bin, run_dir):
        super().__init__(network, app_bin, node_bin, run_dir)
        self.links = PeerLinks()
        self.fault_dir: dict[Node, Path] = {}

    def node_settings(self, node):
        settings = super().node_settings(node)
        peers = [peer for peer in self.network.nodes if node != peer]
        settings["peers"] = [
            f"/ip4/{LOOPBACK}/tcp/{self.links.port(node, peer, 'consensus')}/p2p/{peer.peer_id}"
            for peer in peers
        ]
        settings["mempool_peers"] = [
            f"{LOOPBACK}:{self.links.port(node, peer, 'mempool')}" for peer in peers
        ]
        return settings

    def spawn(self, node, role, cmd):
        if role == "node":
            return super().spawn(
                node, role, cmd, env={**os.environ, "RUST_LOG": "xian_malachite=info"}
            )
        fault = self.fault_dir.get(node)
        if fault is None:
            return super().spawn(node, role, cmd)
        hooks = Path(__file__).with_name("e2e_hooks")
        paths = [str(hooks), *filter(None, [os.environ.get("PYTHONPATH")])]
        return super().spawn(
            node,
            role,
            cmd,
            env={
                **os.environ,
                "PYTHONPATH": os.pathsep.join(paths),
                "XIAN_E2E_TEST_ARM": str(fault),
            },
        )

    async def start_nodes(self, nodes) -> None:
        for node in nodes:
            self.start_app(node)
        async with asyncio.timeout(30):
            while not all(node in self.nodes for node in nodes):
                self.start_listening_nodes()
                await asyncio.sleep(0.05)

    async def stop_node(self, node) -> None:
        pair = [
            process
            for process in (self.nodes.pop(node, None), self.apps.pop(node, None))
            if process is not None
        ]
        await asyncio.to_thread(stop_processes, pair)
        self.abci_socket(node).unlink(missing_ok=True)

    async def close(self) -> None:
        await asyncio.gather(*(self.stop_node(node) for node in self.network.nodes))
        await self.links.close()


class NativePostgres:
    def __init__(self, password_file: Path, image: str) -> None:
        self.password_file = password_file
        self.image = image
        self.container: str | None = None
        self.port: int | None = None

    async def start(self) -> None:
        with socket.create_server((LOOPBACK, 0)) as available:
            self.port = available.getsockname()[1]
        # Docker assigns a new ephemeral publish port after a stop/start.
        cid_file = self.password_file.with_name("postgres.cid")
        try:
            await command(
                "docker",
                "run",
                "--detach",
                "--publish",
                f"{LOOPBACK}:{self.port}:5432",
                "--cidfile",
                cid_file,
                "--env",
                "POSTGRES_USER=xian",
                "--env",
                "POSTGRES_DB=xian",
                "--env",
                "POSTGRES_PASSWORD_FILE=/run/secrets/xian",
                "--mount",
                f"type=bind,source={self.password_file},target=/run/secrets/xian,readonly",
                self.image,
            )
        finally:
            if cid_file.exists():
                self.container = cid_file.read_text().strip()
        await self.wait()

    async def wait(self) -> None:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                await command(
                    "docker",
                    "exec",
                    self.container,
                    "pg_isready",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "xian",
                    timeout=4,
                )
                return
            except (E2EError, subprocess.TimeoutExpired):
                await asyncio.sleep(0.25)
        raise E2EError("native E2E PostgreSQL did not become ready")

    async def stop(self) -> None:
        await command("docker", "stop", self.container)

    async def restart(self) -> None:
        await command("docker", "start", self.container)
        await self.wait()

    async def close(self) -> None:
        if self.container is not None:
            await command("docker", "rm", "-f", "-v", self.container)


def configure_apps(
    network: Localnet, *, database: NativePostgres, bds_index: int, log_level: str
) -> None:
    for node in network.nodes:
        bds = BdsOptions(
            host=LOOPBACK,
            port=database.port,
            database="xian",
            user="xian",
            password_file=str(database.password_file),
            rpc_url=node.rpc_url,
        )
        options = NodeConfigOptions(
            moniker=node.name,
            bds_enabled=node.index == bds_index,
            enable_pruning=False,
            app_logging=AppLoggingOptions(level=log_level),
            metrics=MetricsOptions(enabled=False),
            bds=bds,
        )
        write_toml(
            network.node_home(node) / "app/config/xian.toml",
            render_node_configs(options=options)["xian"],
            private=True,
        )
