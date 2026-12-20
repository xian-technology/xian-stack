"""Rehearse the operator handoff with disposable homes and the actual image."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from malachite_localnet import GENESIS, NETWORK_KEY, VALIDATOR_KEY, GenesisProfile
from validator_network import HOME, TLS_KEY, WORKSPACE, ValidatorNetwork, docker, pack


def transfer(home):
    """Preserve the exact CLI bytes. Only a signing home needs a validator key."""
    files = {
        name: (home / name).read_bytes() for name in (NETWORK_KEY, TLS_KEY, GENESIS, "node.json")
    }
    if "validator_key" in json.loads(files["node.json"]):
        files[VALIDATOR_KEY] = (home / VALIDATOR_KEY).read_bytes()
    return pack(files)


def compare(approved, pins, identity):
    for key in ("config_sha256", "genesis_sha256"):
        if approved[key] != pins[key]:
            raise ValueError(f"deployment check disagrees on {key}")
    for key in ("chain_id", "peer_id", "peer_tls_pin", "validator_address"):
        if approved[key] != identity[key]:
            raise ValueError(f"image check disagrees on {key}")


def prepare(net, index, home, cli, node_bin, validator=True):
    node = net.network.nodes[index]
    source = net.network.node_home(node)
    genesis = net.home / GENESIS
    config = net._config(index, json.loads((net.home / "peer-roster.json").read_bytes()))
    roster = home.with_suffix(".json")
    roster.write_text(json.dumps(config["peer_tls"]["peers"]))
    args = [
        cli,
        "node",
        "malachite",
        "prepare",
        "--runtime",
        "native",
        "--metrics",
        "--node-bin",
        node_bin,
        "--home",
        home,
        "--moniker",
        node.name,
        "--private-ip",
        net._ip(index),
        "--genesis",
        genesis,
        "--genesis-sha256",
        hashlib.sha256(genesis.read_bytes()).hexdigest(),
        "--peer-roster",
        roster,
        "--peer-tls-key",
        source / TLS_KEY,
        "--network-key",
        source / NETWORK_KEY,
    ]
    if validator:
        args.extend(["--validator-key", source / VALIDATOR_KEY])
    for peer in config["peers"]:
        args.extend(["--peer", peer])
    for relay in config["mempool_peers"]:
        args.extend(["--relay-peer", relay])
    return json.loads(subprocess.check_output(args, timeout=60))


def preflight(home, ip, role, deploy):
    files = deploy / "roles/xian_malachite/files"
    subprocess.run(
        [
            sys.executable,
            files / "check_profile.py",
            home,
            role,
            ip,
            "-",
            home.parent / "runtime",
            "native",
        ],
        check=True,
        timeout=15,
    )
    command = [sys.executable, files / "read_prepared_home.py", home, "native", "verify"]
    return json.loads(subprocess.check_output(command, timeout=15))


def initialize(image, home):
    return json.loads(
        docker(
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--tmpfs",
            f"{HOME}:rw,uid=10001,gid=10001,mode=0700",
            "--entrypoint",
            "/bin/sh",
            image,
            "-ec",
            f"umask 077; cd {HOME}; tar xf -; xian-validator check-config; "
            "xian-validator init; xian-replay check-home app; "
            "test -f app/xian/lmdb/data.mdb; if xian-validator init 2>/dev/null; then exit 1; fi",
            data=transfer(home),
        )
    )


def rehearse(args):
    image = docker("image", "inspect", "--format", "{{.Id}}", args.image)
    for profile in (GenesisProfile.STANDARD, GenesisProfile.MATRICT):
        with tempfile.TemporaryDirectory() as work:
            net = ValidatorNetwork(Path(work) / "chain", image)
            net.initialize(profile)
            for i, role in enumerate(("validator", "archive")):
                home = Path(work) / role
                approved = prepare(net, i, home, args.cli, args.node_bin, role == "validator")
                pins = preflight(home, net._ip(i), role, args.deploy)
                compare(approved, pins, initialize(image, home))
                print(json.dumps(dict(profile=profile, role=role, image=image, **approved)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--node-bin", required=True, type=Path)
    parser.add_argument("--deploy", type=Path, default=WORKSPACE / "xian-deploy")
    rehearse(parser.parse_args())
