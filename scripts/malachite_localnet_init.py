"""Build the application genesis and keys using the Xian ABCI environment."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from genesis_fee_policy import genesis_fee_policy
from malachite_localnet import (
    FOUNDER_ACCOUNT,
    FOUNDER_KEY,
    GENESIS,
    NETWORK_KEY,
    VALIDATOR_KEY,
    GenesisProfile,
    Localnet,
    Node,
    is_validator_port,
)
from xian.genesis_builder import build_local_network_genesis
from xian.node_setup import write_json
from xian.validator_keys import MAX_MEMBERS, ValidatorSuite
from xian_accounts import Ed25519Account

BASE_PORT = 37000
MAX_VALIDATORS = 256  # Matches the Malachite node's genesis limit.
BASE58BTC = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
STRICT_ACCOUNT_POLICY = {"version": 2, "transition_chi": 4096}


@dataclass(frozen=True)
class Validator:
    seed: str
    public_key: str
    suite: ValidatorSuite
    member: str
    operator: dict | None = None

    @classmethod
    def ed25519(cls) -> Validator:
        account = Ed25519Account.generate()
        return cls(
            account.private_key, account.public_key, ValidatorSuite.ED25519, account.public_key
        )

    @classmethod
    def ml_dsa_65(cls, chain_id: str) -> Validator:
        from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey
        from xian_py.account_master import create_account_master

        seed = secrets.token_bytes(32)
        key = MLDSA65PrivateKey.from_seed_bytes(seed)
        operator = create_account_master(chain_id, policy_version=STRICT_ACCOUNT_POLICY["version"])
        return cls(
            seed.hex(),
            key.public_key().public_bytes_raw().hex(),
            ValidatorSuite.ML_DSA_65,
            operator["sender"],
            operator,
        )

    def genesis_input(self, node: Node) -> dict:
        return {
            "name": node.name,
            "account_public_key": self.member,
            "validator_public_key_hex": self.public_key,
            "validator_key_type": self.suite.key_type,
        }


def rpc_ports(validators: int, port_offset: int) -> range:
    if validators != 1 and not 4 <= validators <= MAX_VALIDATORS:
        raise ValueError(f"a Malachite localnet requires one validator or 4–{MAX_VALIDATORS}")
    start = BASE_PORT + port_offset
    end = start + validators * 3
    if not is_validator_port(start) or not is_validator_port(end - 1):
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


def genesis_profile_inputs(
    network: Localnet, founder: Ed25519Account, validators: tuple[Validator, ...]
) -> tuple[dict, dict | None]:
    profile = network.genesis_profile
    settings = {"runtime_features": {"zk": False, "matrict": profile is GenesisProfile.MATRICT}}
    if not profile.requires_hybrid_accounts:
        return settings, None

    from xian_py.account_master import create_account_master

    founder_account = create_account_master(
        network.chain_id, founder.public_key, policy_version=STRICT_ACCOUNT_POLICY["version"]
    )
    account_records = {
        validator.member: validator.operator["record"]
        for validator in validators
        if validator.operator is not None
    }
    account_records[founder.public_key] = founder_account["record"]
    settings.update(account_policy=STRICT_ACCOUNT_POLICY, account_records=account_records)
    if profile is GenesisProfile.MATRICT:
        settings.update(
            network="local-matrict", matrict_pool_id=f"{secrets.randbelow(2**256 - 1) + 1:064x}"
        )
    return settings, founder_account


def record_peer_roster(network: Localnet) -> None:
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    peers = []
    for node in network.nodes:
        seed = secrets.token_bytes(32)
        write_private_seed(network.node_home(node) / "peer-tls.key", seed.hex())
        public = MLDSA65PrivateKey.from_seed_bytes(seed).public_key()
        spki = public.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        peers.append(
            {
                "peer_id": node.peer_id,
                "relay": node.mempool_addr,
                "pin": hashlib.sha256(spki).hexdigest(),
            }
        )
    (network.home / "peer-roster.json").write_text(json.dumps(peers, indent=2) + "\n")


def record_node_secrets(
    network: Localnet,
    validators: tuple[Validator, ...],
    identities: tuple[Ed25519Account, ...],
) -> None:
    for node, validator, identity in zip(network.nodes, validators, identities, strict=True):
        node_home = network.node_home(node)
        config = node_home / "app" / "config"
        config.mkdir(parents=True)
        (config / GENESIS).symlink_to(Path("../../..") / GENESIS)
        write_private_seed(node_home / VALIDATOR_KEY, validator.seed)
        write_private_seed(node_home / NETWORK_KEY, identity.private_key)
        if validator.operator is not None:
            write_json(node_home / "operator-account.json", validator.operator, private=True)


def localnet_fee_policy(profile: GenesisProfile, validator_count: int) -> dict[str, object]:
    fees = genesis_fee_policy(os.environ)
    if not profile.requires_hybrid_accounts:
        return fees
    if fees.setdefault("tx_fee_mode", "paid_metered") != "paid_metered":
        raise ValueError(f"the {profile} genesis profile requires paid metering")
    if validator_count > MAX_MEMBERS:
        raise ValueError(f"strict genesis allows up to {MAX_MEMBERS} validators")
    return fees


def initialize(
    home: Path,
    chain_id: str,
    ports: range,
    configs: Path,
    profile: GenesisProfile,
    *,
    permit_records: dict | None = None,
) -> dict:
    if not chain_id or chain_id.strip() != chain_id:
        raise ValueError("a nonempty chain ID without surrounding whitespace is required")
    fees = localnet_fee_policy(profile, len(ports))
    try:
        home.mkdir(parents=True, mode=0o700)
    except FileExistsError as exc:
        raise ValueError(f"Malachite localnet home already exists: {home}") from exc

    try:
        founder = Ed25519Account.generate()
        validators = tuple(
            Validator.ml_dsa_65(chain_id)
            if profile.requires_hybrid_accounts
            else Validator.ed25519()
            for _ in ports
        )
        network_keys = tuple(Ed25519Account.generate() for _ in ports)
        nodes = tuple(
            Node(index, port, port + 1, port + 2, ed25519_peer_id(key.public_key))
            for index, (port, key) in enumerate(zip(ports, network_keys, strict=True))
        )
        network = Localnet(home, chain_id, nodes, profile)
        settings, founder_account = genesis_profile_inputs(network, founder, validators)
        if permit_records:
            if profile is not GenesisProfile.STANDARD:
                raise ValueError("the mixed permit fixture requires standard localnet validators")
            settings.update(
                account_policy={"version": 1, "enrollment_open": False, "transition_chi": 4096},
                account_records=permit_records,
            )
        genesis = build_local_network_genesis(
            chain_id=network.chain_id,
            founder_private_key=founder.private_key,
            validators=[
                validator.genesis_input(node)
                for node, validator in zip(network.nodes, validators, strict=True)
            ],
            contracts_dir=configs / "contracts",
            fee_policy=fees,
            **settings,
        )
        write_json(network.home / GENESIS, genesis)
        if founder_account is None:
            write_private_seed(home / FOUNDER_KEY, founder.private_key)
        else:
            write_json(home / FOUNDER_ACCOUNT, founder_account, private=True)
        record_node_secrets(network, validators, network_keys)
        if network.genesis_profile.requires_hybrid_accounts:
            record_peer_roster(network)
        network.record()
    except BaseException:
        shutil.rmtree(home)
        raise
    return network.status(running=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", type=Path)
    parser.add_argument("chain_id")
    parser.add_argument("nodes", type=int)
    parser.add_argument("port_offset", type=int)
    parser.add_argument("configs_dir", type=Path)
    parser.add_argument("--genesis-profile", type=GenesisProfile, default=GenesisProfile.STANDARD)
    args = parser.parse_args()
    try:
        ports = rpc_ports(args.nodes, args.port_offset)
        print(
            json.dumps(
                initialize(args.home, args.chain_id, ports, args.configs_dir, args.genesis_profile)
            )
        )
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
