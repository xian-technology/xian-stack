import base64
import json
import os
import random
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from textwrap import dedent
from unittest.mock import Mock
from urllib.request import urlopen

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "scripts" / "backend.py"
WORKSPACE = BACKEND.parents[2]
ENTRYPOINT = BACKEND.parents[1] / "docker" / "malachite" / "run-node.sh"


def backend(command, home, *args, check=True, timeout=30):
    return subprocess.run(
        [sys.executable, BACKEND, f"malachite-localnet-{command}", "--home", home, *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def payload(command, home, *args, timeout=30):
    result = backend(command, home, *args, check=False, timeout=timeout)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_localnet_starts_with_node_in_cargo_target_dir(network, monkeypatch):
    home, _, binaries = network
    target = home / "cargo-build"
    release = target / "release"
    release.mkdir(parents=True)
    shutil.copy2(binaries[-1], release / "xian-malachite")
    monkeypatch.setenv("CARGO_TARGET_DIR", str(target))
    try:
        assert payload("start", home, *binaries[:2], "--timeout-seconds", "2")["ready"]
    finally:
        payload("stop", home)


def fixture_binary(root, name, source):
    path = root / name
    path.write_text(f"#!{sys.executable}\n{dedent(source)}", encoding="utf-8")
    path.chmod(0o700)
    return path


NODE_CONFIG = ["--config", "/var/lib/xian/malachite/node.json"]
APP_HOME = ["--app-home", "/var/lib/xian/malachite/app"]


@pytest.mark.parametrize(
    ("operation", "operator_args", "native_prefix", "native_options"),
    [
        (
            "snapshot-export",
            ["--output", "/archive/a b.bin", "--witness-config", "/peer/node.json"],
            NODE_CONFIG,
            APP_HOME,
        ),
        ("snapshot-restore", ["--archive", "/archive/a b.bin"], NODE_CONFIG, APP_HOME),
        ("snapshot-witness", ["--snapshot-height", "42"], NODE_CONFIG, []),
        ("inspect-store", [], NODE_CONFIG, []),
        ("signer-keygen", ["--home", "/signer/private"], [], []),
        ("signer-init", ["--home", "/signer/private"], [], []),
        ("signer-serve", ["--home", "/signer/private"], [], []),
    ],
)
def test_container_recovery_commands_run_without_an_application(
    tmp_path, monkeypatch, operation, operator_args, native_prefix, native_options
):
    fixture_binary(tmp_path, "xian-abci", "raise RuntimeError('application startup is unexpected')")
    fixture_binary(tmp_path, "xian-malachite", "import json, sys\nprint(json.dumps(sys.argv[1:]))")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    result = subprocess.run(
        ["bash", ENTRYPOINT, operation, *operator_args], capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [*native_prefix, operation, *native_options, *operator_args]


@pytest.fixture
def network(tmp_path):
    home = tmp_path / "malachite-localnet"
    node_home = home / "node-0"
    node_home.mkdir(parents=True)
    with ExitStack() as stack:
        ports = []
        for _ in range(3):
            port_socket = stack.enter_context(socket.socket())
            port_socket.bind(("127.0.0.1", 0))
            ports.append(port_socket.getsockname()[1])

    (home / "network.json").write_text(
        json.dumps(
            {
                "chain_id": "xian-malachite-local-1",
                "nodes": [
                    {
                        "index": 0,
                        "rpc_port": ports[0],
                        "p2p_port": ports[1],
                        "mempool_port": ports[2],
                        "peer_id": "unused-single-validator-peer-id",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (home / "genesis.json").write_text('{"chain_id":"xian-malachite-local-1"}', encoding="utf-8")

    app_bin = fixture_binary(
        tmp_path,
        "xian-abci",
        """
        import os
        import socket
        import sys
        import time
        from pathlib import Path

        with socket.socket(socket.AF_UNIX) as server:
            server.bind(sys.argv[sys.argv.index("--socket") + 1])
            server.listen()
            print("application ready", flush=True)
            if marker := os.getenv("FAKE_XIAN_APP_EXIT_FILE"):
                while not Path(marker).exists():
                    time.sleep(0.01)
                sys.exit(9)
            server.accept()
        """,
    )
    node_bin = fixture_binary(
        tmp_path,
        "xian-malachite",
        """
        import json
        import os
        import sys
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from pathlib import Path

        config = json.loads(Path(sys.argv[sys.argv.index("--config") + 1]).read_text())
        assert Path(config["abci_addr"]).is_socket()
        assert Path(config["network_key"]).name == "network.key"
        assert config["network_key"] != config["validator_key"]
        host, port = config["rpc_addr"].split(":")
        chain_id = os.getenv("FAKE_XIAN_CHAIN_ID", "xian-malachite-local-1")

        height = json.loads(os.getenv("FAKE_XIAN_HEIGHT", '"7"'))

        class StatusHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/ready" and os.getenv("FAKE_XIAN_UNREADY"):
                    self.send_response(503)
                    self.end_headers()
                    return
                status = {"result": {
                    "node_info": {
                        "network": chain_id,
                        "id": os.getenv("FAKE_XIAN_PEER_ID", "unused-single-validator-peer-id"),
                        "version": os.getenv("FAKE_XIAN_VERSION", "xian-malachite/0.1.0"),
                    },
                    "sync_info": {
                        "latest_block_height": height,
                        "latest_app_hash": "test-hash",
                        "catching_up": False,
                    },
                }}
                if os.getenv("FAKE_XIAN_STATUS_ERROR"):
                    status["error"] = {"code": -32000, "message": "unavailable"}
                body = json.dumps(status)
                if self.path == "/ready":
                    body = os.getenv("FAKE_XIAN_READY", '{"result":{"height":"7"}}')
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body.encode())

        with HTTPServer((host, int(port)), StatusHandler) as server:
            print("node ready", flush=True)
            server.serve_forever()
        """,
    )
    return home, ports, ("--app-bin", app_bin, "--node-bin", node_bin)


def test_backend_starts_monitors_and_stops_a_native_localnet(network, monkeypatch):
    home, ports, binaries = network
    assert payload("status", home)["running"] is False
    monkeypatch.setenv("PATH", f"{home.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    try:
        started = payload("start", home, "--abci-dir", home.parent / "no-checkout")
        assert started["running"] is True
        assert started["nodes"][0]["height"] == 7
        assert started["nodes"][0]["catching_up"] is False
        assert started["nodes"][0]["rpc_url"] == f"http://127.0.0.1:{ports[0]}"
        assert backend("start", home, *binaries, check=False).returncode == 1
        logs = payload("logs", home, "--lines", "20")
        assert "application ready" in logs["app"]
        assert "node ready" in logs["node"]
    finally:
        backend("stop", home, check=False)
    assert payload("stop", home)["running"] is False


def test_status_cannot_count_one_live_validator_twice(network):
    home, _, binaries = network
    path = home / "network.json"
    original = path.read_text()
    try:
        assert payload("start", home, *binaries)["ready"]
        manifest = json.loads(original)
        manifest["nodes"].append(dict(manifest["nodes"][0], index=1))
        path.write_text(json.dumps(manifest))
        status = backend("status", home, check=False)
        assert status.returncode == 1, status.stdout
        assert "invalid Malachite localnet metadata" in status.stderr
    finally:
        path.write_text(original)
        backend("stop", home, check=False)


def test_backend_start_requires_native_readiness_even_at_a_committed_height(network, monkeypatch):
    home, _, binaries = network
    monkeypatch.setenv("FAKE_XIAN_UNREADY", "1")
    try:
        started = backend("start", home, *binaries, "--timeout-seconds", "2", check=False)
        assert started.returncode == 1
        assert "did not start" in started.stderr
        assert payload("status", home)["running"] is False
    finally:
        backend("stop", home, check=False)


def test_backend_shuts_down_the_group_when_the_application_exits(network, monkeypatch):
    home, _, binaries = network
    marker = home / "exit-app"
    monkeypatch.setenv("FAKE_XIAN_APP_EXIT_FILE", str(marker))
    try:
        assert payload("start", home, *binaries, "--timeout-seconds", "2")["ready"]
        marker.touch()
        deadline = time.monotonic() + 2
        while payload("status", home)["running"] and time.monotonic() < deadline:
            time.sleep(0.05)
        assert payload("status", home)["running"] is False
        log = payload("logs", home)["supervisor"]
        assert f"application exited with status 9. See {home / 'node-0' / 'app.log'}" in log
    finally:
        payload("stop", home)


@pytest.mark.parametrize("role", ["app", "node"])
def test_a_failed_start_leads_to_the_log_of_the_process_that_exited(network, role):
    home, _, binaries = network
    args = [*binaries, f"--{role}-bin", "/usr/bin/false", "--timeout-seconds", "5"]
    started = backend("start", home, *args, check=False)
    assert started.returncode == 1 and "did not start" in started.stderr
    assert f"See {home / 'node-0' / f'{role}.log'}" in payload("logs", home)["supervisor"]


def test_stop_ends_validators_that_outlived_their_supervisor(network):
    home, _, binaries = network
    assert payload("start", home, *binaries, "--timeout-seconds", "10")["ready"]
    supervisors = subprocess.run(
        ["pgrep", "-f", f"malachite_localnet_supervisor.py {home}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert len(supervisors) == 1
    os.kill(int(supervisors[0]), signal.SIGKILL)

    assert payload("status", home)["ready"]
    assert "already running" in backend("start", home, *binaries, check=False).stderr
    payload("stop", home)

    try:
        assert payload("start", home, *binaries, "--timeout-seconds", "10")["ready"]
    finally:
        payload("stop", home)


def test_backend_json_request_returns_the_same_status(network):
    home, _, _ = network
    result = subprocess.run(
        [sys.executable, BACKEND, "--request-json", "-"],
        input=json.dumps(
            {
                "schema_version": 1,
                "command": "malachite-localnet-status",
                "options": {"home": str(home)},
            }
        ),
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert json.loads(result.stdout) == payload("status", home)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("rpc_port", "37000"),
        ("rpc_port", 1023),
        ("p2p_port", 37001.0),
        ("mempool_port", 65536),
        ("index", 1),
        ("index", False),
        ("peer_id", ""),
        ("peer_id", 1),
    ],
)
def test_localnet_rejects_invalid_recorded_nodes(network, field, value, monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import Localnet

    home, _, _ = network
    path = home / "network.json"
    manifest = json.loads(path.read_text())
    manifest["nodes"][0][field] = value
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="invalid Malachite localnet metadata"):
        Localnet.load(home)


@pytest.mark.parametrize("conflict", ["peer_id", "same_port", "other_node_port", None])
def test_localnet_requires_distinct_peers_and_listener_ports(network, monkeypatch, conflict):
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import Localnet

    home, _, _ = network
    path = home / "network.json"
    manifest = json.loads(path.read_text())
    first = manifest["nodes"][0]
    first.update(rpc_port=8000, p2p_port=8001, mempool_port=8002)
    second = dict(index=1, peer_id="other", rpc_port=9000, p2p_port=9001, mempool_port=9002)
    if conflict == "peer_id":
        second["peer_id"] = first["peer_id"]
    if conflict == "same_port":
        second["mempool_port"] = second["rpc_port"]
    if conflict == "other_node_port":
        second["rpc_port"] = first["p2p_port"]
    manifest["nodes"].append(second)
    path.write_text(json.dumps(manifest))
    if conflict:
        with pytest.raises(ValueError, match="invalid Malachite localnet metadata"):
            Localnet.load(home)
    else:
        assert len(Localnet.load(home).nodes) == 2


@pytest.mark.parametrize("value", [0, "0", "7", 2**64 - 1, str(2**64 - 1)])
def test_status_height_preserves_integer_values(monkeypatch, value):
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import status_height

    assert status_height(value) == int(value)


@pytest.mark.parametrize("value", [False, True, 1.5, 1.0, "３", "1_0", "", None, -1, 2**64])
def test_status_height_rejects_invalid_values(monkeypatch, value):
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import status_height

    with pytest.raises(ValueError):
        status_height(value)


def test_rpc_probe_rejects_truncated_success(monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import probe_result

    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    valid = b'{"result":{"height":"7"}}'.ljust(65536)
    response.read = BytesIO(valid).read
    assert probe_result(connection, "/ready") == {"height": "7"}
    response.read = BytesIO(valid + b"!").read
    with pytest.raises(ValueError, match="too large"):
        probe_result(connection, "/status")


def test_localnet_accepts_port_boundaries(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import Localnet, Node

    network = Localnet(tmp_path, "test", (Node(0, 1024, 37000, 65535, "peer"),))
    network.record()
    assert Localnet.load(tmp_path) == network


@pytest.mark.parametrize("command", ["status", "stop", "logs", "start"])
def test_home_that_is_a_file_is_reported_without_a_traceback(tmp_path, command):
    home = tmp_path / "notes.txt"
    home.write_text("not a localnet")
    result = backend(command, home, check=False)
    assert result.returncode == 1
    assert str(home) in result.stderr
    assert "Traceback" not in result.stderr


def test_init_writes_shared_genesis_and_private_keys(tmp_path):
    home = tmp_path / "chain-home"
    args = [
        sys.executable,
        BACKEND.with_name("malachite_localnet_init.py"),
        home,
        "xian-malachite-init-check-1",
        "4",
        "200",
        WORKSPACE / "xian-configs",
    ]
    result = subprocess.run(args, check=True, capture_output=True, text=True, timeout=30)
    status = json.loads(result.stdout)
    genesis_path = Path(status["genesis_file"])
    genesis = json.loads(genesis_path.read_bytes())
    assert genesis["chain_id"] == "xian-malachite-init-check-1"
    assert len(genesis["validators"]) == 4
    assert genesis["consensus_params"]["validator"]["pub_key_types"] == ["ed25519"]
    entries = {row["key"]: row["value"] for row in genesis["abci_genesis"]["genesis"]}
    assert entries["__runtime_features.matrict"] is False
    assert "con_native_shielded_pool.__source__" not in entries
    assert stat.S_IMODE(home.stat().st_mode) == 0o700
    assert [node["rpc_url"] for node in status["nodes"]] == [
        "http://127.0.0.1:37200",
        "http://127.0.0.1:37203",
        "http://127.0.0.1:37206",
        "http://127.0.0.1:37209",
    ]
    keys = set()
    for node in status["nodes"]:
        node_home = home / node["name"]
        assert (node_home / "app/config/genesis.json").samefile(genesis_path)
        for key_name in ("validator.key", "network.key"):
            key = node_home / key_name
            assert stat.S_IMODE(key.stat().st_mode) == 0o600
            keys.add(bytes.fromhex(key.read_text().strip()))
    assert len(keys) == 8
    assert {len(key) for key in keys} == {32}
    founder = Path(status["founder_key_file"])
    assert stat.S_IMODE(founder.stat().st_mode) == 0o600
    assert bytes.fromhex(founder.read_text().strip()) not in keys

    manifest = json.loads((home / "network.json").read_bytes())
    peer_ids = [node["peer_id"] for node in manifest["nodes"]]
    assert len(set(peer_ids)) == 4
    assert all(peer_id.startswith("12D3KooW") for peer_id in peer_ids)

    original_genesis = genesis_path.read_bytes()
    duplicate = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert duplicate.returncode == 1
    assert "home already exists" in duplicate.stderr
    assert genesis_path.read_bytes() == original_genesis


@pytest.mark.parametrize("profile", ["strict", "matrict"])
def test_strict_genesis_profiles_use_hybrid_custody_and_ml_dsa(tmp_path, monkeypatch, profile):
    from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey
    from xian_py.account_master import account_backup_from_master
    from xian_py.hybrid import HybridWallet
    from xian_runtime_types.encoding import decode_wire_numbers

    monkeypatch.delenv("XIAN_TX_FEE_MODE", raising=False)
    monkeypatch.delenv("XIAN_MAX_BLOCK_CHI", raising=False)
    home = tmp_path / "genesis"
    result = payload("init", home, "--genesis-profile", profile, timeout=90)
    genesis = json.loads(Path(result["genesis_file"]).read_bytes())
    entries = {row["key"]: row["value"] for row in genesis["abci_genesis"]["genesis"]}
    assert result["genesis_profile"] == profile
    assert payload("status", home) == result
    assert "founder_key_file" not in result
    assert entries["__runtime_features.matrict"] is (profile == "matrict")
    assert entries["__runtime_features.zk"] is False
    if profile == "matrict":
        assert len(bytes.fromhex(entries["__matrict_pool_id"])) == 32
    else:
        assert "__matrict_pool_id" not in entries
        assert "con_native_shielded_pool.__source__" not in entries
    assert entries["__fee_policy"]["tx_fee_mode"] == "paid_metered"
    assert entries["__fee_policy"]["max_block_chi"] == 3_000_000
    assert entries["_accounts.policy"]["version"] == 2
    assert genesis["consensus_params"]["validator"]["pub_key_types"] == ["ml_dsa_65"]

    founder = Path(result["founder_account_file"])
    assert stat.S_IMODE(founder.stat().st_mode) == 0o600
    master = json.loads(founder.read_bytes())
    payer = HybridWallet(account_backup_from_master(master, "active"))
    assert entries[f"_accounts.records:{payer.public_key}"] == payer.public_record
    assert decode_wire_numbers(entries[f"currency.balances:{payer.public_key}"]) > 0

    assert len(genesis["validators"]) == 4
    for validator in genesis["validators"]:
        local_home = home / validator["name"]
        key = bytes.fromhex((local_home / "validator.key").read_text().strip())
        pub_key = MLDSA65PrivateKey.from_seed_bytes(key).public_key().public_bytes_raw()
        assert validator["pub_key"]["type"] == "ml_dsa_65"
        assert base64.b64decode(validator["pub_key"]["value"], validate=True) == pub_key
        operator = json.loads((local_home / "operator-account.json").read_bytes())
        assert operator["record"] == entries[f"_accounts.records:{operator['sender']}"]


@pytest.mark.parametrize("profile", ["strict", "matrict"])
def test_strict_profiles_reject_free_fees_before_creating_the_home(tmp_path, monkeypatch, profile):
    monkeypatch.setenv("XIAN_TX_FEE_MODE", "free_metered")
    home = tmp_path / "genesis"
    result = backend("init", home, "--genesis-profile", profile, check=False, timeout=90)
    assert result.returncode == 1
    assert "requires paid metering" in result.stderr
    assert not home.exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("FAKE_XIAN_CHAIN_ID", "different-chain"),
        ("FAKE_XIAN_PEER_ID", "different-peer"),
        ("FAKE_XIAN_VERSION", "unsupported/0.0.0"),
        ("FAKE_XIAN_HEIGHT", "true"),
        ("FAKE_XIAN_HEIGHT", "1.5"),
        ("FAKE_XIAN_HEIGHT", "1e400"),
        ("FAKE_XIAN_HEIGHT", '"1_0"'),
        ("FAKE_XIAN_STATUS_ERROR", "1"),
        ("FAKE_XIAN_READY", '{"result":{"height":"7"},"error":{"code":-32000}}'),
        ("FAKE_XIAN_READY", '{"result":{}}'),
        ("FAKE_XIAN_READY", '{"result":{"height":7.5}}'),
        ("FAKE_XIAN_READY", '{"result":{"height":"6"}}'),
        ("FAKE_XIAN_READY", "not JSON"),
    ],
)
def test_failed_readiness_stops_the_processes(network, monkeypatch, field, value):
    home, _, binaries = network
    monkeypatch.setenv(field, value)
    try:
        result = backend("start", home, *binaries, "--timeout-seconds", "1", check=False)
        assert result.returncode == 1
        assert "did not start" in result.stderr
        assert payload("status", home)["running"] is False
    finally:
        payload("stop", home)


def test_readiness_allows_a_new_block_between_probes(network, monkeypatch):
    home, _, binaries = network
    monkeypatch.setenv("FAKE_XIAN_READY", '{"result":{"height":8}}')
    try:
        started = payload("start", home, *binaries, "--timeout-seconds", "5")
        assert started["ready"]
        assert started["nodes"][0]["height"] == 7
    finally:
        payload("stop", home)


def test_start_refuses_an_occupied_port(network):
    home, ports, binaries = network
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", ports[1]))
        listener.listen()
        result = backend("start", home, *binaries, check=False)
        assert result.returncode == 1
        assert str(ports[1]) in result.stderr
    assert payload("status", home)["running"] is False


def free_port_offset(validators):
    port_count = validators * 3
    # Keep the range outside the default client ephemeral ports on macOS and Linux.
    for base_port in random.sample(range(20_000, 30_000 - port_count + 1), 20):
        with ExitStack() as stack:
            try:
                for port in range(base_port, base_port + port_count):
                    extra = stack.enter_context(socket.socket())
                    extra.bind(("127.0.0.1", port))
                    extra.listen(1)
            except OSError:
                continue
            return base_port - 37000
    pytest.fail(f"could not find {port_count} consecutive loopback ports")


def rpc(url, request):
    with urlopen(f"{url}/{request}", timeout=5) as response:
        result = json.load(response)
    assert "result" in result, result
    return result["result"]


def wait_for_height(urls, height):
    deadline = time.monotonic() + 30
    while True:
        heights = [int(rpc(url, "status")["sync_info"]["latest_block_height"]) for url in urls]
        if min(heights) >= height:
            return
        assert time.monotonic() < deadline, f"validators did not reach {height}: {heights}"
        time.sleep(0.2)


def relay_payment(started, recipient):
    from xian_py import Wallet, Xian

    submit_url = started["nodes"][0]["rpc_url"]
    genesis = json.loads(Path(started["genesis_file"]).read_bytes())
    sender_address = genesis["validators"][0]["address"]
    founder = Wallet(Path(started["founder_key_file"]).read_text().strip())
    with Xian(submit_url, chain_id=started["chain_id"], wallet=founder) as client:
        # A transaction may land in the submitting validator's next block. Wait for a
        # block proposed by another validator to prove that admission crossed peers.
        for amount in range(1, 5):
            payment = client.send_tx(
                "currency",
                "transfer",
                {"amount": 1, "to": recipient},
                chi=100000,
                mode="checktx",
                wait_for_tx=True,
                timeout_seconds=18.0,
                poll_interval_seconds=0.1,
            )
            assert payment.finalized and payment.receipt.success, payment.message
            height = int(payment.receipt.raw["result"]["height"])
            proposer = rpc(submit_url, f"block?height={height}")["block"]["header"]
            if proposer["proposer_address"] != sender_address:
                return payment.tx_hash, height, amount
    pytest.fail("none of the submitted transfers reached a different proposer")


def verify_payment(urls, chain_id, tx_hash, height, recipient, amount):
    from xian_py import Xian

    wait_for_height(urls, height + 1)
    hashes = set()
    for url in urls:
        with Xian(url, chain_id=chain_id) as client:
            assert client.get_tx(tx_hash).success
            assert client.get_balance(recipient) == amount
        page = rpc(url, f"committed_blocks?after_height={height - 1}&limit=1")
        assert page["chain_id"] == chain_id and int(page["next_after_height"]) == height
        (block,) = page["blocks"]
        header = rpc(url, f"commit?height={height + 1}")["signed_header"]
        app_hash = block["block_results"]["app_hash"]
        assert header["header"]["app_hash"] == base64.b64decode(app_hash).hex().upper()
        assert header["header"]["last_block_id"] == block["block_id"]
        assert header["commit"]["malachite"]["certificate"]
        hashes.add(app_hash)
    assert len(hashes) == 1 and "" not in hashes
    return hashes.pop()


def verify_operator_observations(urls):
    # The five equal-power validators can finalize without every vote.
    voters = 0
    for url in urls:
        signing = rpc(url, "status")["signing"]
        assert signing["mode"] == "local" and signing["session_up"]
        assert signing["failures_total"] == 0
        if signing["last_precommit_height"] > 0:
            voters += 1
        response = rpc(url, "abci_query?path=%2Fretention_policy")["response"]
        assert response["code"] == 0
        policy = json.loads(base64.b64decode(response["value"], validate=True))
        assert policy["indexed_height"] is None
        height = int(policy["height"])
        block = rpc(url, f"block?height={height}")
        assert policy["block_hash"] == block["block_id"]["hash"].lower()
    assert voters * 3 > len(urls) * 2


def test_native_malachite_relay_and_restart(tmp_path):
    from xian_py import Wallet

    node_bin = os.environ.get("XIAN_MALACHITE_E2E_NODE_BIN")
    if node_bin is None:
        pytest.skip("set XIAN_MALACHITE_E2E_NODE_BIN to a built xian-malachite binary")

    validators = 5
    home = tmp_path / "five-validator-localnet"
    payload(
        "init",
        home,
        "--nodes",
        str(validators),
        "--port-offset",
        str(free_port_offset(validators)),
        timeout=180,
    )
    try:
        start_args = ("--node-bin", node_bin, "--timeout-seconds", "60")
        started = payload("start", home, *start_args, timeout=80)
        urls = [node["rpc_url"] for node in started["nodes"]]
        assert len(urls) == validators
        chain_id = started["chain_id"]
        recipient = Wallet().public_key
        transaction, height, amount = relay_payment(started, recipient)
        app_hash = verify_payment(urls, chain_id, transaction, height, recipient, amount)

        verify_operator_observations(urls)
        assert payload("stop", home)["running"] is False
        restarted = payload("start", home, *start_args, timeout=80)
        wait_for_height(urls, max(node["height"] for node in restarted["nodes"]) + 2)
        assert verify_payment(urls, chain_id, transaction, height, recipient, amount) == app_hash
        verify_operator_observations(urls)
    finally:
        payload("stop", home)


@pytest.fixture
def fake_intentkit(monkeypatch, tmp_path):
    repo = tmp_path / "intentkit"
    repo.mkdir()
    (repo / ".env.example").write_text("ENCRYPTION_KEYS=\n")
    (repo / "docker-compose.yml").touch()
    monkeypatch.setenv("XIAN_INTENTKIT_DIR", str(repo))
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    log = tmp_path / "docker.jsonl"
    fixture_binary(
        tmp_path,
        "docker",
        f"""
        import json, os, sys
        with open({str(log)!r}, "a") as out:
            print(json.dumps({{"args": sys.argv, "env": os.environ["XIAN_INTENTKIT_ENV_FILE"],
                              "project": os.environ["XIAN_INTENTKIT_PROJECT_NAME"]}}),file=out)
        if "ps" in sys.argv:
            print(json.dumps([{{"Service": x, "State":"running"}} for x in
                              ("db","rustfs","redis","api","xian-events","frontend")]))
        if "hostname" in sys.argv:
            print("172.19.0.5")
        if "python3" in sys.argv and os.environ.get("FAIL_RPC_PROBE"):
            sys.exit(1)
    """,
    )
    (tmp_path / "podman").symlink_to(tmp_path / "docker")
    return log


@pytest.mark.parametrize("engine", ["docker", "podman"])
def test_native_intentkit_lifecycle(network, fake_intentkit, monkeypatch, engine):
    monkeypatch.setenv("XIAN_CONTAINER_RUNTIME", engine)
    home, _, binaries = network
    log = fake_intentkit
    try:
        started = payload("start", home, *binaries, "--intentkit", "--intentkit-port", "48111")
        assert started["intentkit_running"]
        assert started["intentkit"] == "http://127.0.0.1:48111"
        settings = Path(started["intentkit_env_file"])
        assert settings.is_relative_to(home)
        values = settings.read_text()
        assert "XIAN_LOCALNET_CHAIN_ID=" + started["chain_id"] in values
        assert ":" + str(started["nodes"][0]["rpc_url"].split(":")[-1]) in values
        assert "abci:26657" not in values
        monkeypatch.delenv("XIAN_CONTAINER_RUNTIME")
        status = payload("status", home)
        assert status["intentkit_running"]
        assert status["intentkit"] == started["intentkit"]
    finally:
        stopped = payload("stop", home)
    assert stopped["intentkit_stopped"]
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert {Path(call["args"][0]).name for call in calls} == {engine}
    assert len({call["project"] for call in calls}) == 1
    assert any("down" in call["args"] for call in calls)
    assert settings.exists()
    assert "intentkit_running" not in payload("status", home)


def test_failed_intentkit_start_stops_native_node(network, monkeypatch, tmp_path):
    home, _, binaries = network
    monkeypatch.setenv("XIAN_INTENTKIT_DIR", str(tmp_path / "missing"))
    result = backend("start", home, *binaries, "--intentkit", check=False)
    assert result.returncode != 0 and "xian-intentkit" in result.stderr
    assert not payload("status", home)["running"]


def test_failed_container_rpc_check_rolls_back_both_services(network, monkeypatch, fake_intentkit):
    home, _, binaries = network
    monkeypatch.setenv("FAIL_RPC_PROBE", "1")
    result = backend("start", home, *binaries, "--intentkit", check=False)
    assert result.returncode != 0
    assert not payload("status", home)["running"]
    assert "down" in json.loads(fake_intentkit.read_text().splitlines()[-1])["args"]


def test_supervisor_stops_intentkit_on_app_failure(network, monkeypatch, fake_intentkit):
    home, _, binaries = network
    marker = home / "exit-app"
    monkeypatch.setenv("FAKE_XIAN_APP_EXIT_FILE", str(marker))
    try:
        assert payload("start", home, *binaries, "--intentkit")["intentkit_running"]
        marker.touch()
        deadline = time.monotonic() + 5
        while payload("status", home)["running"] and time.monotonic() < deadline:
            time.sleep(0.05)
        status = payload("status", home)
        assert not status["running"]
        assert "intentkit_running" not in status
        # A concurrent status probe may log compose ps after down.
        calls = [json.loads(line)["args"] for line in fake_intentkit.read_text().splitlines()]
        lifecycle = [call for call in calls if "up" in call or "down" in call]
        if sys.platform == "linux":
            # Linux starts dependencies first to discover their private IPs.
            dependencies = lifecycle.pop(0)
            assert "up" in dependencies
            assert dependencies[-3:] == ["db", "redis", "rustfs"]
        start, stop = lifecycle
        assert "up" in start and "api" in start
        assert "down" in stop
    finally:
        payload("stop", home)
