"""Packaged validator topology and lifecycle without a Docker daemon."""

import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from malachite_localnet import GenesisProfile
from validator_network import ValidatorNetwork


@pytest.fixture
def docker(monkeypatch):
    calls = []
    run = subprocess.run

    def record(command, *args, **kwargs):
        if command[0] != "docker":
            return run(command, *args, **kwargs)
        assert kwargs["check"] is True
        calls.append((command[1:], kwargs["input"]))
        return subprocess.CompletedProcess(command, 0, stdout=b"sha256:local\n")

    monkeypatch.setattr(subprocess, "run", record)
    return calls


def unpack(data, host, profile):
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        assert sorted(archive.getnames()) == [
            "genesis.json",
            "network.key",
            "node.json",
            "peer-tls.key",
            "validator.key",
        ]
        for entry in archive:
            assert entry.isfile() and entry.mode == 0o600
            if entry.name.endswith(".key"):
                assert archive.extractfile(entry).read() == (host / entry.name).read_bytes()
        genesis = json.load(archive.extractfile("genesis.json"))
        rows = {r["key"]: r["value"] for r in genesis["abci_genesis"]["genesis"]}
        assert rows["__fee_policy"]["tx_fee_mode"] == "paid_metered"
        assert rows.get("__runtime_features.matrict", False) is (profile is GenesisProfile.MATRICT)
        return json.load(archive.extractfile("node.json"))


def installed(net, node, calls):
    i = node.index
    assert net.urls[i] == node.rpc_url
    volume = net.volume(i) + ":/var/lib/xian/malachite"
    run, create = [(args, data) for args, data in calls if volume in args]
    for args, _ in (run, create):
        assert "sha256:local" in args
        assert "--read-only" in args and "10001:10001" in args
        assert "never" in args
    args, data = run
    assert args[0] == "run" and "none" in args
    assert "xian-validator init" in args[-1]
    config = unpack(data, net.network.node_home(node), net.network.genesis_profile)
    args, _ = create
    assert args[0] == "create" and args[args.index("--name") + 1] == net.container(i)
    ip = args[args.index("--ip") + 1]
    assert ip == str(net.subnet[2 + i])
    assert config["rpc_addr"] == ip + ":26657"
    assert config["p2p_addr"] == f"/ip4/{ip}/tcp/26656"
    assert config["mempool_addr"] == ip + ":26658"
    assert config["abci_addr"] == "/var/lib/xian/malachite/app/replay.sock"
    assert args[args.index("--publish") + 1] == f"127.0.0.1:{node.rpc_port}:26657"
    return config


@pytest.mark.parametrize("profile", [GenesisProfile.STANDARD, GenesisProfile.MATRICT])
def test_install_private_validator_homes(tmp_path, profile, docker, monkeypatch):
    monkeypatch.setenv("XIAN_TX_FEE_MODE", "free_metered")
    net = ValidatorNetwork(tmp_path / "home")
    net.initialize(profile)
    assert not docker
    assert net.network.genesis_profile == profile
    assert len(net.urls) == 5
    with pytest.raises(subprocess.CalledProcessError):
        net.initialize(profile)
    net.install()
    configs = [installed(net, node, docker) for node in net.network.nodes]
    roster = json.loads((net.home / "peer-roster.json").read_text())
    for i, config in enumerate(configs):
        linked = [j for j in range(5) if i != j]
        assert config["peers"] == [
            configs[j]["p2p_addr"] + "/p2p/" + roster[j]["peer_id"] for j in linked
        ]
        assert config["mempool_peers"] == [configs[j]["mempool_addr"] for j in linked]
        assert config["peer_tls"]["peers"] == [
            dict(roster[j], relay=configs[j]["mempool_addr"]) for j in linked
        ]
    net.cleanup()


def test_restart_reuses_volume_and_cleanup_is_idempotent(tmp_path, docker):
    net = ValidatorNetwork(tmp_path / "home")
    net.initialize(GenesisProfile.STANDARD)
    net.install()
    nodes = [net.container(i) for i in range(5)]
    docker.clear()
    net.start()
    net.kill(1)
    net.start(1)
    net.stop(4)
    net.restart(4)
    net.stop()
    assert [args for args, _ in docker] == [
        ["start", *nodes],
        ["kill", nodes[1]],
        ["start", nodes[1]],
        ["stop", nodes[4]],
        ["restart", nodes[4]],
        ["stop", *nodes],
    ]
    docker.clear()
    net.cleanup()
    net.cleanup()
    expected = []
    for i in reversed(range(5)):
        expected.extend([["rm", "-f", nodes[i]], ["volume", "rm", net.volume(i)]])
    assert [args for args, _ in docker] == [*expected, ["network", "rm", net.name]]


def test_private_subnet_addresses(tmp_path, monkeypatch):
    monkeypatch.setattr("secrets.randbelow", lambda n: n - 1)
    net = ValidatorNetwork(tmp_path / "home")
    assert str(net.subnet) == "10.191.255.0/24"


def test_cleanup_after_partial_install(tmp_path, docker):
    net = ValidatorNetwork(tmp_path / "home")
    net.initialize(GenesisProfile.STANDARD)
    (net.home / "node-1/network.key").unlink()
    with pytest.raises(FileNotFoundError):
        net.install()
    docker.clear()
    net.cleanup()
    assert [args for args, _ in docker] == [
        ["rm", "-f", net.container(0)],
        ["volume", "rm", net.volume(0)],
        ["network", "rm", net.name],
    ]


def test_snapshot_replica_cannot_inherit_signing_history(tmp_path, docker):
    net = ValidatorNetwork(tmp_path / "home")
    net.initialize(GenesisProfile.STANDARD)
    net.install()
    original = net.container(4)
    donor = net.volume(4)
    docker.clear()
    net.install_replica(4)
    assert net.container(4) != original and net.volume(4) != donor
    assert docker[0][0] == ["stop", original]
    args, bundle = next(call for call in docker if call[1])
    assert "xian-validator init-snapshot" in args[-1]
    assert net.volume(4) + ":/var/lib/xian/malachite" in args
    with tarfile.open(fileobj=io.BytesIO(bundle)) as archive:
        assert sorted(archive.getnames()) == [
            "genesis.json",
            "network.key",
            "node.json",
            "peer-tls.key",
        ]
        assert "validator_key" not in json.load(archive.extractfile("node.json"))
    net.start()
    assert original not in docker[-1][0]
    net.cleanup()
    assert ["volume", "rm", donor] in [args for args, _ in docker]
