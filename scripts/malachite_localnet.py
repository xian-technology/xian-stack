"""Native development topology for a fresh Xian chain backed by Malachite."""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import IO

LOOPBACK = "127.0.0.1"
DEFAULT_CHAIN_ID = "xian-malachite-local-1"
DEFAULT_VALIDATORS = 4
MANIFEST = "network.json"
GENESIS = "genesis.json"
VALIDATOR_KEY = "validator.key"
NETWORK_KEY = "network.key"
FOUNDER_KEY = "founder.key"
FOUNDER_ACCOUNT = "founder-account.json"
CONTROL = "runtime.json"
SUPERVISOR_LOG = "supervisor.log"
SUPERVISOR_LOCK = ".supervisor.lock"
POLL_INTERVAL = 0.1
STOP_TIMEOUT = 15
PROBE_BYTES = 65536


class GenesisProfile(StrEnum):
    STANDARD = "standard"
    STRICT = "strict"
    MATRICT = "matrict"

    @property
    def requires_hybrid_accounts(self) -> bool:
        return self in (GenesisProfile.STRICT, GenesisProfile.MATRICT)


def is_validator_port(port: int) -> bool:
    return type(port) is int and 1024 <= port <= 65535


@dataclass(frozen=True)
class Node:
    index: int
    rpc_port: int
    p2p_port: int
    mempool_port: int
    peer_id: str

    @classmethod
    def from_record(cls, index: int, data: dict) -> Node:
        node = cls(**data)
        if type(node.index) is not int or node.index != index:
            raise ValueError("node index does not match its position")
        if not isinstance(node.peer_id, str) or not node.peer_id:
            raise ValueError("missing peer ID")
        if not all(map(is_validator_port, node.ports)):
            raise ValueError("invalid validator port")
        return node

    @property
    def ports(self) -> tuple[int, int, int]:
        return self.rpc_port, self.p2p_port, self.mempool_port

    @property
    def name(self) -> str:
        return f"node-{self.index}"

    @property
    def moniker(self) -> str:
        return self.name

    @property
    def rpc_url(self) -> str:
        return f"http://{LOOPBACK}:{self.rpc_port}"

    @property
    def p2p_addr(self) -> str:
        return f"/ip4/{LOOPBACK}/tcp/{self.p2p_port}"

    @property
    def peer_addr(self) -> str:
        return f"{self.p2p_addr}/p2p/{self.peer_id}"

    @property
    def mempool_addr(self) -> str:
        return f"{LOOPBACK}:{self.mempool_port}"


def listener_ports(nodes: tuple[Node, ...]) -> list[int]:
    return [port for node in nodes for port in node.ports]


def recorded_nodes(records: list[dict]) -> tuple[Node, ...]:
    nodes = tuple(Node.from_record(i, data) for i, data in enumerate(records))
    if len({node.peer_id for node in nodes}) != len(nodes):
        raise ValueError("duplicate validator peer ID")
    ports = listener_ports(nodes)
    if len(set(ports)) != len(ports):
        raise ValueError("duplicate validator port")
    return nodes


@dataclass(frozen=True)
class Localnet:
    home: Path
    chain_id: str
    nodes: tuple[Node, ...]
    genesis_profile: GenesisProfile = GenesisProfile.STANDARD

    @classmethod
    def load(cls, home: Path) -> Localnet:
        try:
            manifest = json.loads((home / MANIFEST).read_text(encoding="utf-8"))
            nodes = recorded_nodes(manifest["nodes"])
            chain_id = manifest["chain_id"]
            profile = GenesisProfile(manifest.get("genesis_profile", GenesisProfile.STANDARD))
        except FileNotFoundError as exc:
            raise ValueError(
                f"Malachite localnet metadata not found in {home}. Run init first."
            ) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid Malachite localnet metadata in {home}") from exc
        if not nodes or not isinstance(chain_id, str) or not chain_id:
            raise ValueError(f"invalid Malachite localnet metadata in {home}")
        return cls(home, chain_id, nodes, profile)

    def record(self) -> None:
        manifest_path = self.home / MANIFEST
        temporary = manifest_path.with_suffix(".tmp")
        manifest = {
            "chain_id": self.chain_id,
            "genesis_profile": self.genesis_profile,
            "nodes": [asdict(node) for node in self.nodes],
        }
        temporary.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
        temporary.replace(manifest_path)

    def observer_ports(self) -> range:
        start = self.nodes[-1].mempool_port + 1
        if start + 2 > 65535:
            raise ValueError("five-node E2E needs three additional ports for the replica")
        return range(start, start + 3)

    def node_home(self, node: Node) -> Path:
        return self.home / node.name

    def node_config(self, node: Node, socket_path: Path) -> dict:
        home = self.node_home(node)
        peers = [other for other in self.nodes if other.peer_id != node.peer_id]
        settings = {
            "genesis_path": str(self.home / GENESIS),
            "data_dir": str(home / "consensus"),
            "abci_addr": str(socket_path),
            "rpc_addr": f"{LOOPBACK}:{node.rpc_port}",
            "p2p_addr": node.p2p_addr,
            "peers": [peer.peer_addr for peer in peers],
            "mempool_addr": node.mempool_addr,
            "mempool_peers": [peer.mempool_addr for peer in peers],
            "network_key": str(home / NETWORK_KEY),
            "validator_key": str(home / VALIDATOR_KEY),
            "moniker": node.name,
        }

        if self.genesis_profile.requires_hybrid_accounts:
            roster = json.loads((self.home / "peer-roster.json").read_text())
            settings["peer_tls"] = {
                "key": str(home / "peer-tls.key"),
                "peers": [peer for peer in roster if peer["peer_id"] != node.peer_id],
            }
        return settings

    def status(self, *, running: bool) -> dict:
        nodes = [node_status(node, self.chain_id, running) for node in self.nodes]
        if self.genesis_profile.requires_hybrid_accounts:
            founder = {"founder_account_file": str(self.home / FOUNDER_ACCOUNT)}
        else:
            founder = {"founder_key_file": str(self.home / FOUNDER_KEY)}
        return {
            "engine": "malachite",
            "home": str(self.home),
            "chain_id": self.chain_id,
            "genesis_profile": self.genesis_profile,
            "genesis_file": str(self.home / GENESIS),
            **founder,
            "running": running,
            "ready": all(node["ready"] for node in nodes),
            "nodes": nodes,
        }


def status_height(value: object) -> int:
    """Accept an unsigned 64-bit height as JSON integer or decimal text."""
    digits = str(value)
    if not digits.isascii() or not digits.isdecimal():
        raise ValueError("invalid block height")
    height = int(digits)
    if height >= 2**64:
        raise ValueError("block height exceeds u64")
    return height


def probe_result(connection: http.client.HTTPConnection, path: str) -> dict:
    connection.request("GET", path)
    response = connection.getresponse()
    if response.status != 200:
        raise ValueError(f"{path} returned HTTP {response.status}")
    body = response.read(PROBE_BYTES + 1)
    if len(body) > PROBE_BYTES:
        raise ValueError(f"{path} response too large")
    envelope = json.loads(body)
    if not isinstance(envelope, dict) or "error" in envelope:
        raise ValueError(f"{path} did not return a successful RPC reply")
    return envelope["result"]


def node_status(node: Node, chain_id: str, running: bool) -> dict:
    status = {"index": node.index, "name": node.name, "rpc_url": node.rpc_url, "ready": False}
    if not running:
        return status
    connection = http.client.HTTPConnection(LOOPBACK, node.rpc_port, timeout=0.25)
    try:
        result = probe_result(connection, "/status")
        node_info = result["node_info"]
        if (
            node_info["network"] != chain_id
            or node_info["id"] != node.peer_id
            or not str(node_info["version"]).startswith("xian-malachite/")
        ):
            return status
        sync_info = result["sync_info"]
        height = status_height(sync_info["latest_block_height"])
        catching_up = sync_info["catching_up"]
        status.update(
            height=height, app_hash=sync_info.get("latest_app_hash"), catching_up=catching_up
        )
        if height > 0 and catching_up is False:
            # Another block can commit between requests. An older checkpoint
            # cannot establish readiness for the state just reported.
            ready = probe_result(connection, "/ready")
            status["ready"] = status_height(ready["height"]) >= height
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError):
        pass
    finally:
        connection.close()
    return status


@contextmanager
def reserve_ports(network: Localnet, *, extra_ports=()):
    """Keep local listeners out of the OS allocator until the caller is ready."""
    with ExitStack() as stack:
        for port in [*listener_ports(network.nodes), *extra_ports]:
            try:
                stack.enter_context(socket.create_server((LOOPBACK, port)))
            except OSError as exc:
                raise ValueError(
                    f"cannot bind Malachite localnet port {port}: {exc.strerror}"
                ) from exc
        yield


def acquire_lock(lock: IO[bytes]) -> bool:
    import fcntl

    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def is_running(network: Localnet) -> bool:
    with (network.home / SUPERVISOR_LOCK).open("a+b") as lock:
        return not acquire_lock(lock)


def find_binary(explicit: str | None, in_repo: Path, name: str) -> Path:
    if explicit is not None:
        candidate = Path(explicit).expanduser().resolve()
        if shutil.which(candidate) is not None:
            return candidate
        raise ValueError(f"executable {name} not found at {candidate}")
    default = shutil.which(in_repo) or shutil.which(name)
    if default is not None:
        return Path(default).absolute()
    raise ValueError(f"executable {name} not found. Expected {in_repo} or {name} on PATH.")


NODE_CRATE = "malachite-node"
CRATE_BINARIES = {NODE_CRATE: "xian-malachite", "native-app": "xian-replay"}


def release_binary(abci_dir: Path, *, cargo_cwd: Path, crate: str = NODE_CRATE) -> Path:
    target_dir = os.environ.get("CARGO_TARGET_DIR")
    target = cargo_cwd / target_dir if target_dir else abci_dir / crate / "target"
    return target / "release" / CRATE_BINARIES[crate]


def start(network: Localnet, *, app_bin: Path, node_bin: Path, timeout_seconds: float) -> dict:
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("--timeout-seconds must be positive and finite")
    supervisor_script = Path(__file__).with_name("malachite_localnet_supervisor.py")
    with (network.home / SUPERVISOR_LOCK).open("a+b") as lock:
        if not acquire_lock(lock):
            raise ValueError(f"Malachite localnet is already running in {network.home}")
        # Preflight only. The supervisor needs these ports as soon as it starts.
        with reserve_ports(network):
            pass
        fd = lock.fileno()
        with (network.home / SUPERVISOR_LOG).open("ab") as log:
            supervisor = subprocess.Popen(
                [sys.executable, supervisor_script, network.home, app_bin, node_bin, str(fd)],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                pass_fds=(fd,),
            )
    try:
        return wait_for_start(network, supervisor, timeout_seconds)
    except BaseException:
        if supervisor.poll() is None:
            supervisor.terminate()
            supervisor.wait(timeout=STOP_TIMEOUT)
        raise


def wait_for_start(network: Localnet, supervisor: subprocess.Popen, timeout_seconds: float) -> dict:
    deadline = time.monotonic() + timeout_seconds
    while supervisor.poll() is None and time.monotonic() < deadline:
        status = network.status(running=True)
        if status["ready"]:
            return status
        time.sleep(POLL_INTERVAL)
    raise RuntimeError(f"Malachite localnet did not start. See {network.home / SUPERVISOR_LOG}.")


def stop(network: Localnet) -> dict:
    deadline = time.monotonic() + STOP_TIMEOUT
    control_file = network.home / CONTROL
    while is_running(network) and time.monotonic() < deadline:
        try:
            state = json.loads(control_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            time.sleep(POLL_INTERVAL)
            continue
        if not request_shutdown(Path(state["socket"])):
            # Only its children still hold the lock, so the group id is theirs.
            with suppress(ProcessLookupError):
                os.killpg(state["process_group"], signal.SIGTERM)
        while is_running(network) and time.monotonic() < deadline:
            time.sleep(POLL_INTERVAL)
        break
    if is_running(network):
        raise RuntimeError(f"Malachite localnet did not stop. See {network.home / SUPERVISOR_LOG}.")
    return network.status(running=False)


def request_shutdown(control_path: Path) -> bool:
    try:
        with socket.socket(socket.AF_UNIX) as control:
            control.settimeout(1)
            control.connect(str(control_path))
            control.sendall(b"stop")
        return True
    except (FileNotFoundError, ConnectionRefusedError):
        return False


def log_tail(path: Path, lines: int) -> str:
    try:
        with path.open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 65536))
            return "\n".join(log.read(65536).decode(errors="replace").splitlines()[-lines:])
    except FileNotFoundError:
        return ""


def logs(network: Localnet, index: int, lines: int) -> dict:
    if not 0 <= index < len(network.nodes):
        raise ValueError("--node must identify an initialized localnet validator")
    if lines < 1:
        raise ValueError("--lines must be positive")
    node_home = network.node_home(network.nodes[index])
    return {
        "node_index": index,
        "node": log_tail(node_home / "node.log", lines),
        "app": log_tail(node_home / "app.log", lines),
        "supervisor": log_tail(network.home / SUPERVISOR_LOG, lines),
    }


def add_localnet_commands(subparsers: argparse._SubParsersAction, *, default_home: Path) -> None:
    parsers = {}
    for action in ("init", "start", "stop", "status", "logs"):
        parser = subparsers.add_parser(f"malachite-localnet-{action}")
        parser.set_defaults(malachite_action=action)
        parser.add_argument("--home", default=str(default_home))
        parsers[action] = parser

    init = parsers["init"]
    init.add_argument("--chain-id", default=DEFAULT_CHAIN_ID)
    init.add_argument("--nodes", type=int, default=DEFAULT_VALIDATORS)
    init.add_argument("--port-offset", type=int, default=0)
    init.add_argument("--configs-dir")
    init.add_argument("--abci-dir")
    init.add_argument(
        "--genesis-profile",
        type=GenesisProfile,
        choices=list(GenesisProfile),
        default=GenesisProfile.STANDARD,
    )

    start_parser = parsers["start"]
    start_parser.add_argument("--intentkit", action=argparse.BooleanOptionalAction, default=False)
    start_parser.add_argument("--intentkit-port", type=int, default=38000)
    start_parser.add_argument("--intentkit-api-port", type=int, default=38080)
    start_parser.add_argument("--abci-dir")
    start_parser.add_argument("--node-bin")
    start_parser.add_argument("--app-bin")
    start_parser.add_argument("--timeout-seconds", type=float, default=90.0)

    logs_parser = parsers["logs"]
    logs_parser.add_argument("--node", type=int, default=0)
    logs_parser.add_argument("--lines", type=int, default=50)
