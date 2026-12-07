"""Build the application genesis and keys using the Xian ABCI environment."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from genesis_fee_policy import genesis_fee_policy
from malachite_localnet import GENESIS, NETWORK_KEY, VALIDATOR_KEY, Localnet, Node
from xian.genesis_builder import build_local_network_genesis
from xian.node_setup import generate_validator_material, write_json
from xian_accounts import Ed25519Account

BASE_PORT = 37000
MAX_VALIDATORS = 256  # Matches the Malachite node's genesis limit.
BASE58BTC = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def rpc_ports(validators: int, port_offset: int) -> range:
    if validators != 1 and not 4 <= validators <= MAX_VALIDATORS:
        raise ValueError(f"a Malachite localnet requires one validator or 4–{MAX_VALIDATORS}")
    start = BASE_PORT + port_offset
    end = start + validators * 3
    if start < 1024 or end > 65536:
        raise ValueError("the requested validator ports must be between 1024 and 65535")
    return range(start, end, 3)


def ed25519_peer_id(public_key_hex: str) -> str:
    public_key = bytes.fromhex(public_key_hex)
    if len(public_key) != 32:
        raise ValueError("a libp2p Ed25519 public key must have 32 bytes")
    # libp2p PublicKey protobuf: field 1 is key type Ed25519, field 2 is the 32-byte key.
    wire_key = b"\x08\x01\x12\x20" + public_key
    # Identity multihash 0x00, then the payload length and bytes. Base58 encodes the
    # single leading zero as "1"; the remaining bytes form a nonzero integer.
    value = int.from_bytes(bytes([len(wire_key)]) + wire_key, "big")
    digits = []
    while value:
        value, remainder = divmod(value, len(BASE58BTC))
        digits.append(BASE58BTC[remainder])
    return "1" + "".join(reversed(digits))


def write_private_seed(path: Path, seed: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as key:
        key.write(seed + "\n")


def initialize(home: Path, chain_id: str, ports: range, configs: Path) -> dict:
    if not chain_id or chain_id.strip() != chain_id:
        raise ValueError("a nonempty chain ID without surrounding whitespace is required")
    try:
        home.mkdir(parents=True, mode=0o700)
    except FileExistsError as exc:
        raise ValueError(f"Malachite localnet home already exists: {home}") from exc

    try:
        material = [generate_validator_material() for _ in ports]
        network_keys = [Ed25519Account.generate() for _ in ports]
        nodes = tuple(
            Node(index, port, port + 1, port + 2, ed25519_peer_id(key.public_key))
            for index, (port, key) in enumerate(zip(ports, network_keys, strict=True))
        )
        network = Localnet(home, chain_id, nodes)
        genesis = build_local_network_genesis(
            chain_id=network.chain_id,
            founder_private_key=material[0]["validator_private_key_hex"],
            validators=[
                {
                    "name": node.name,
                    "account_public_key": keys["validator_public_key_hex"],
                    "priv_validator_key": keys["priv_validator_key"],
                }
                for node, keys in zip(network.nodes, material, strict=True)
            ],
            contracts_dir=configs / "contracts",
            runtime_features={"zk": False, "matrict": False},
            fee_policy=genesis_fee_policy(os.environ),
        )
        write_json(network.home / GENESIS, genesis)
        for node, keys, identity in zip(network.nodes, material, network_keys, strict=True):
            node_home = network.node_home(node)
            config = node_home / "app" / "config"
            config.mkdir(parents=True)
            (config / GENESIS).symlink_to(Path("../../..") / GENESIS)
            write_private_seed(node_home / VALIDATOR_KEY, keys["validator_private_key_hex"])
            write_private_seed(node_home / NETWORK_KEY, identity.private_key)
        network.record()
    except BaseException:
        shutil.rmtree(home)
        raise
    return network.status(running=False)


if __name__ == "__main__":
    home_arg, chain_id_arg, nodes_arg, port_offset_arg, configs_arg = sys.argv[1:]
    try:
        ports = rpc_ports(int(nodes_arg), int(port_offset_arg))
        print(json.dumps(initialize(Path(home_arg), chain_id_arg, ports, Path(configs_arg))))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
