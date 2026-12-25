"""Fresh five-validator Docker rehearsal, driven by separate host tooling.

Use initialize(profile), optionally fund additional test wallets in the local
genesis, then install() and start(). Stop all validators before exporting a
checkpoint. Always cleanup() in finally. The host directory remains private
and belongs to the caller.
"""

import io
import json
import os
import secrets
import subprocess
import sys
import tarfile
from contextlib import ExitStack
from ipaddress import IPv4Network
from pathlib import Path

from malachite_localnet import (
    GENESIS,
    LOOPBACK,
    NETWORK_KEY,
    VALIDATOR_KEY,
    GenesisProfile,
    Localnet,
)
from malachite_localnet_init import record_peer_roster

HOME = "/var/lib/xian/malachite"
TLS_KEY = "peer-tls.key"
WORKSPACE = Path(__file__).resolve().parents[2]


def docker(*args: str, data: bytes | None = None) -> str:
    result = subprocess.run(
        ["docker", *args], input=data, stdout=subprocess.PIPE, check=True, timeout=120
    )
    return result.stdout.decode().strip()


def _bundle(network: Localnet, index: int, config: dict) -> bytes:
    """Allow only node credentials. Replicas never receive a validator key."""
    source = network.node_home(network.nodes[index])
    files = {name: (source / name).read_bytes() for name in (NETWORK_KEY, TLS_KEY)}
    if "validator_key" in config:
        files[VALIDATOR_KEY] = (source / VALIDATOR_KEY).read_bytes()
    files[GENESIS] = (network.home / GENESIS).read_bytes()
    files["node.json"] = json.dumps(config).encode()
    return pack(files)


def pack(files: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.mode = 0o600
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return output.getvalue()


class ValidatorNetwork:
    network: Localnet

    def __init__(
        self, home: Path, image: str = "xian-validator:local", *, port_offset: int = -9_800
    ):
        self.home = home.resolve()
        self.image = image
        self.port_offset = port_offset
        self.name = "xian-check-" + secrets.token_hex(8)
        self.subnet = IPv4Network(f"10.{64 + secrets.randbelow(128)}.{secrets.randbelow(256)}.0/24")
        self._resources = ExitStack()
        self._replica: int | None = None

    def initialize(self, profile: GenesisProfile) -> None:
        """Use the host interpreter with the sibling development dependencies."""
        subprocess.run(
            [
                sys.executable,
                Path(__file__).with_name("malachite_localnet_init.py"),
                self.home,
                self.name,
                "5",
                str(self.port_offset),
                WORKSPACE / "xian-configs",
                "--genesis-profile",
                str(profile),
            ],
            env=dict(os.environ, XIAN_TX_FEE_MODE="paid_metered"),
            stdout=subprocess.DEVNULL,
            check=True,
            timeout=120,
        )
        self.network = Localnet.load(self.home)
        # Standard localnets otherwise have only loopback peer credentials.
        if not self.network.genesis_profile.requires_hybrid_accounts:
            record_peer_roster(self.network)

    @property
    def urls(self) -> list[str]:
        return [node.rpc_url for node in self.network.nodes]

    def container(self, index: int) -> str:
        suffix = "-replica" if self._replica == index else ""
        return f"{self.name}-{index}{suffix}"

    def volume(self, index: int) -> str:
        return f"{self.container(index)}-data"

    def _ip(self, index: int) -> str:
        return str(self.subnet[2 + index])

    def _config(self, index: int, roster: list[dict]) -> dict:
        peers = [p for p in self.network.nodes if p.index != index]
        ip = self._ip(index)
        bindings = [dict(roster[p.index], relay=f"{self._ip(p.index)}:26658") for p in peers]
        return {
            "moniker": self.network.nodes[index].name,
            "genesis_path": GENESIS,
            "data_dir": "consensus",
            "abci_addr": f"{HOME}/app/replay.sock",
            "network_key": NETWORK_KEY,
            "validator_key": VALIDATOR_KEY,
            "peer_tls": {"key": TLS_KEY, "peers": bindings},
            "rpc_addr": f"{ip}:26657",
            "p2p_addr": f"/ip4/{ip}/tcp/26656",
            "mempool_addr": f"{ip}:26658",
            "peers": [f"/ip4/{self._ip(p.index)}/tcp/26656/p2p/{p.peer_id}" for p in peers],
            "mempool_peers": [binding["relay"] for binding in bindings],
        }

    def install(self) -> None:
        """Resolve the local tag once so all five peers run the same image."""
        self.image = docker("image", "inspect", "--format", "{{.Id}}", self.image)
        roster = json.loads((self.home / "peer-roster.json").read_text())
        docker("network", "create", "--subnet", str(self.subnet), self.name)
        self._resources.callback(docker, "network", "rm", self.name)
        for node in self.network.nodes:
            config = self._config(node.index, roster)
            (self.network.node_home(node) / "node.json").write_text(json.dumps(config))
            self._install_node(node.index, config)

    def install_replica(self, index: int) -> None:
        """Reuse only a stopped peer's transport identity on a fresh volume."""
        if self._replica is not None:
            raise RuntimeError("already installed a replica")
        self.stop(index)
        node = self.network.nodes[index]
        config = json.loads((self.network.node_home(node) / "node.json").read_text())
        del config["validator_key"]
        self._replica = index
        self._install_node(index, config)

    def _install_node(self, index: int, config: dict) -> None:
        bundle = _bundle(self.network, index, config)
        init = "init-snapshot" if index == self._replica else "init"
        name = self.container(index)
        volume = self.volume(index)
        docker("volume", "create", volume)
        self._resources.callback(docker, "volume", "rm", volume)
        options = (
            "--read-only",
            "--user",
            "10001:10001",
            "--pull",
            "never",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--volume",
            f"{volume}:{HOME}",
        )
        docker(
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            *options,
            "--entrypoint",
            "/bin/sh",
            self.image,
            "-ec",
            f"umask 077; tar -xf - -C {HOME}; exec xian-validator {init}",
            data=bundle,
        )
        rpc = self.network.nodes[index].rpc_port
        docker(
            "create",
            "--name",
            name,
            "--network",
            self.name,
            "--ip",
            self._ip(index),
            "--publish",
            f"{LOOPBACK}:{rpc}:26657",
            "--stop-timeout",
            "30",
            *options,
            self.image,
        )
        self._resources.callback(docker, "rm", "-f", name)

    def _targets(self, index: int | None) -> list[str]:
        if index is None:
            return [self.container(node.index) for node in self.network.nodes]
        return [self.container(index)]

    def start(self, index: int | None = None) -> None:
        docker("start", *self._targets(index))

    def stop(self, index: int | None = None) -> None:
        docker("stop", *self._targets(index))

    def kill(self, index: int) -> None:
        docker("kill", self.container(index))

    def restart(self, index: int) -> None:
        docker("restart", self.container(index))

    def cleanup(self) -> None:
        self._resources.close()
