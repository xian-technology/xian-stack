"""Recover a stopped peer as a non-signing replica on a fresh Docker volume."""

import hashlib
import json

from localnet_matrict import require
from validator_network import HOME, docker


def offline(net, index, *command, source=None):
    """Move only the selected public artifact between isolated volumes."""
    options = [
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--volume",
        f"{net.volume(index)}:{HOME}",
    ]
    if source is None:
        return docker(*options, net.image, *command)
    return docker(
        *options,
        "-i",
        "--entrypoint",
        "/bin/sh",
        net.image,
        "-ec",
        f'umask 077; cat > {HOME}/input; exec xian-validator "$@"',
        "sh",
        *command,
        data=source.read_bytes(),
    )


def inspect_app(net, index):
    return json.loads(offline(net, index, "inspect-app"))


def restore_peer(net, index, point, trusted):
    """All nodes must be stopped. Node zero has the certified successor."""
    height = str(point["height"])
    witness = net.home / "witness"
    offline(net, 0, "snapshot-witness", "--snapshot-height", height, "--output", f"{HOME}/witness")
    docker("cp", f"{net.container(0)}:{HOME}/witness", str(witness))
    exported = offline(
        net,
        index,
        "snapshot-export",
        "--witness",
        f"{HOME}/input",
        "--output",
        f"{HOME}/snapshot",
        source=witness,
    )
    archive = net.home / "snapshot"
    docker("cp", f"{net.container(index)}:{HOME}/snapshot", str(archive))
    report = json.loads(exported)
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    app_hash, block_id = trusted
    require(
        report["height"] == point["height"]
        and report["app_hash"] == point["app_hash"] == app_hash.lower()
        and report["block_hash"] == point["block_id"] == block_id.lower()
        and report["sha256"] == digest,
        "snapshot differs from the witnessed checkpoint",
    )
    net.install_replica(index)
    restored = offline(
        net,
        index,
        "snapshot-restore",
        "--archive",
        f"{HOME}/input",
        "--height",
        height,
        "--app-hash",
        app_hash,
        "--block-hash",
        block_id,
        "--sha256",
        digest,
        source=archive,
    )
    require(json.loads(restored) == report, "snapshot reports differ")
    require(inspect_app(net, index) == point, "restored application checkpoint changed")
    return report
