"""Opt-in strict validator rehearsal on an internal Docker bridge, without published ports."""

import io
import json
import os
import secrets
import shutil
import subprocess
import tarfile
import time
from contextlib import ExitStack

import pytest
from test_malachite_localnet import payload

HOME = "/var/lib/xian/malachite"
RPC = """import json,sys,urllib.request
with urllib.request.urlopen("http://127.0.0.1:26657/"+sys.argv[1],timeout=3) as response:
    print(json.dumps(json.load(response)["result"]))
"""


def docker(*args, check=True):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=90)
    if check and result.returncode:
        pytest.fail(result.stderr[-1200:])
    return (result.stdout + result.stderr if args[0] == "logs" else result.stdout).strip()


def rpc(node, method):
    response = docker("exec", node, "python", "-c", RPC, method, check=False)
    return json.loads(response) if response else None


def height(node):
    status = rpc(node, "status")
    if status is None:
        assert docker("inspect", "--format", "{{.State.Running}}", node) == "true", docker(
            "logs", "--tail", "10", node, check=False
        )
        return None
    return int(status["sync_info"]["latest_block_height"])


def wait_height(nodes, target, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        heights = [height(n) for n in nodes]
        if all(h is not None and h >= target for h in heights):
            print(f"Reached {target} on {len(nodes)} peers at {heights}")
            return min(heights)
        time.sleep(1)
    pytest.fail(f"timeout waiting for {target}, heights {heights}")


def prepare(home, node, peers, ips):
    host = home / node["name"]
    dest = host / "app/config/genesis.json"
    dest.unlink()
    shutil.copyfile(home / "genesis.json", dest)
    others = [peer for peer in peers if peer != node]
    bindings = [
        {"peer_id": p["peer_id"], "pin": p["pin"], "relay": f"{ips[p['name']]}:26658"}
        for p in others
    ]
    ip = ips[node["name"]]
    config = {
        "moniker": node["name"],
        "genesis_path": "app/config/genesis.json",
        "data_dir": "consensus",
        "network_key": "network.key",
        "validator_key": "validator.key",
        "abci_addr": "/run/xian/malachite.sock",
        "rpc_addr": "127.0.0.1:26657",
        "peer_tls": {"key": "peer-tls.key", "peers": bindings},
        "p2p_addr": f"/ip4/{ip}/tcp/26656",
        "mempool_addr": f"{ip}:26658",
        "peers": [f"/ip4/{ips[p['name']]}/tcp/26656/p2p/{p['peer_id']}" for p in others],
        "mempool_peers": [p["relay"] for p in bindings],
    }
    (host / "node.json").write_text(json.dumps(config))
    (host / "operator-account.json").unlink()
    return host


def install_home(host, name):
    # Docker Desktop can preserve the Mac UID even when copying into a root
    # volume. Set ownership in the archive and keep all seeds at 0600.
    def owned_by_root(entry):
        return entry.replace(uid=0, gid=0, uname="root", gname="root")

    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w") as archive:
        archive.add(host, arcname="." if host.is_dir() else host.name, filter=owned_by_root)
    subprocess.run(
        ["docker", "cp", "-", name + ":" + HOME], input=content.getvalue(), check=True, timeout=30
    )


def launch(cleanup, image, net, home):
    topology = json.loads((home / "network.json").read_bytes())
    roster = {r["peer_id"]: r["pin"] for r in json.loads((home / "peer-roster.json").read_bytes())}
    peers = [
        {"name": f"node-{n['index']}", "peer_id": n["peer_id"], "pin": roster[n["peer_id"]]}
        for n in topology["nodes"]
    ]
    prefix = f"10.{secrets.randbelow(128) + 64}.{secrets.randbelow(256)}"
    ips = {peer["name"]: f"{prefix}.{i + 2}" for i, peer in enumerate(peers)}
    docker("network", "create", "--internal", "--subnet", prefix + ".0/24", net)
    cleanup.callback(docker, "network", "rm", net)
    names = []
    for peer in peers:
        host = prepare(home, peer, peers, ips)
        name = net + "-" + peer["name"]
        docker(
            "create",
            "--name",
            name,
            "--network",
            net,
            "--ip",
            ips[peer["name"]],
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--volume",
            HOME,
            "--pull",
            "never",
            image,
        )
        cleanup.callback(docker, "rm", "-fv", name)
        install_home(host, name)
        names.append(name)
    docker("start", *names)
    return names


def check_agreement(nodes, at):
    headers = []
    for node in nodes:
        commit = rpc(node, f"commit?height={at}")["signed_header"]
        assert commit["commit"]["malachite"]["certificate"]
        header = commit["header"]
        headers.append((header["last_block_id"]["hash"], header["app_hash"]))
    assert all(headers[0]) and len(set(headers)) == 1
    print(f"Certified agreement at {at} on block and application hash {headers[0]}")


def rotate_peer(home, nodes):
    # The old peer ID and validator key alone must not permit reconnection.
    peer = nodes[-1]
    result = docker(
        "exec", peer, "xian-malachite", "peer-keygen", "--output", HOME + "/rotated.key"
    )
    new_pin = json.loads(result)["peer_tls_pin"]
    old_id = json.loads((home / "network.json").read_bytes())["nodes"][-1]["peer_id"]
    docker("stop", "--time", "30", peer)
    config_path = home / f"node-{len(nodes) - 1}" / "node.json"
    config = json.loads(config_path.read_bytes())
    config["peer_tls"]["key"] = "rotated.key"
    config_path.write_text(json.dumps(config))
    install_home(config_path, peer)
    docker("start", peer)
    isolated = wait_height([peer], 1)
    target = height(nodes[0]) + 5
    wait_height(nodes[:-1], target)
    assert height(peer) == isolated
    print(f"Unenrolled key isolated at {isolated} while quorum reached {target}")

    # Replace only the roster files and keep each store and signing journal.
    docker("stop", "--time", "30", *nodes)
    for index, name in enumerate(nodes[:-1]):
        config_path = home / f"node-{index}" / "node.json"
        config = json.loads(config_path.read_bytes())
        (binding,) = [p for p in config["peer_tls"]["peers"] if p["peer_id"] == old_id]
        binding["pin"] = new_pin
        config_path.write_text(json.dumps(config))
        install_home(config_path, name)
    docker("start", *nodes)
    check_agreement(nodes, wait_height(nodes, target + 4))


def test_strict_isolated_validator_rejoin(tmp_path, monkeypatch):
    image = os.environ.get("XIAN_REHEARSAL_IMAGE")
    if not image:
        pytest.skip("set XIAN_REHEARSAL_IMAGE to a locally built native node image")
    monkeypatch.delenv("XIAN_TX_FEE_MODE", raising=False)
    net = "xian-check-" + secrets.token_hex(5)
    home = tmp_path / "chain"
    payload(
        "init", home, "--nodes", "4", "--genesis-profile", "strict", "--chain-id", net, timeout=120
    )
    with ExitStack() as cleanup:
        nodes = launch(cleanup, image, net, home)
        check_agreement(nodes, wait_height(nodes, 4))
        offline = nodes[-1]
        docker("stop", "--time", "30", offline)
        before = height(nodes[0])
        continued = wait_height(nodes[:-1], before + 4)
        docker("start", offline)
        check_agreement(nodes, wait_height(nodes, continued + 3))
        rotate_peer(home, nodes)
