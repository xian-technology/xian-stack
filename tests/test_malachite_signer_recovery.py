"""Exercise same-key recovery with a live quorum and one signing authority."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from test_malachite_localnet import BACKEND, free_port_offset, payload, rpc


def until(check, description, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.1)
    pytest.fail(f"timed out waiting for {description}")


def native_json(binary, *args):
    result = subprocess.run([binary, *args], capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def signer_ready(path):
    with socket.socket(socket.AF_UNIX) as connection:
        try:
            connection.connect(str(path))
        except OSError:
            return False
        return True


def test_native_remote_signer_recovers_on_a_certified_fresh_store(tmp_path, monkeypatch):
    executable = os.environ.get("XIAN_MALACHITE_E2E_NODE_BIN")
    if executable is None:
        pytest.skip("set XIAN_MALACHITE_E2E_NODE_BIN to a built xian-malachite binary")
    binary = Path(executable).resolve()
    app_binary = Path(sys.executable).with_name("xian-abci")
    monkeypatch.syspath_prepend(str(BACKEND.parent))
    from malachite_localnet import Localnet, Node, node_status
    from malachite_localnet_supervisor import Supervisor, stop_processes

    home = tmp_path / "chain"
    monkeypatch.delenv("XIAN_TX_FEE_MODE", raising=False)
    payload(
        "init",
        home,
        "--nodes",
        "5",
        "--genesis-profile",
        "strict",
        "--port-offset",
        str(free_port_offset(6)),
        timeout=90,
    )
    network = Localnet.load(home)
    original, witness, *others = network.nodes
    original_home = network.node_home(original)
    genesis = home / "genesis.json"

    with TemporaryDirectory(prefix="xian-sign-", dir="/tmp") as directory:
        runtime = Path(directory)
        signer_home = runtime / "signer"
        signer_home.mkdir(mode=0o700)
        # The strict-genesis fixture generated its roster first. Supply that
        # one unstarted key to the same staged path as signer-keygen.
        shutil.move(original_home / "validator.key", signer_home / "provisioning-ml_dsa_65.key")
        signer_args = ("--home", signer_home, "--genesis", genesis, "--peer-id", original.peer_id)
        signer = native_json(binary, "signer-init", *signer_args)
        remote = {"socket": signer["socket"], "public_key": signer["validator_public_key"]}
        donor_index = len(network.nodes)
        replacement = replace(original, index=donor_index + 1)
        donor_port = network.nodes[-1].rpc_port + 3
        donor_home = home / f"node-{donor_index}"
        replacement_home = network.node_home(replacement)
        for extra in (donor_home, replacement_home):
            (extra / "app/config").mkdir(parents=True, mode=0o700)
            (extra / "app/config/genesis.json").symlink_to(genesis)
        key = native_json(binary, "keygen", "--output", donor_home / "network.key")
        donor = Node(donor_index, donor_port, donor_port + 1, donor_port + 2, key["peer_id"])
        roster_file = home / "peer-roster.json"
        roster = json.loads(roster_file.read_text())
        assert len({peer["pin"] for peer in roster}) == len(network.nodes)
        tls = native_json(binary, "peer-keygen", "--output", donor_home / "peer-tls.key")
        roster.append(
            {"peer_id": donor.peer_id, "relay": donor.mempool_addr, "pin": tls["peer_tls_pin"]}
        )
        roster_file.write_text(json.dumps(roster))
        for filename in ("network.key", "peer-tls.key"):
            shutil.copy2(original_home / filename, replacement_home / filename)

        class RecoverySupervisor(Supervisor):
            def node_settings(self, node):
                settings = super().node_settings(node)
                if node in (original, replacement):
                    settings.update(validator_key=None, remote_signer=remote)
                    settings["peers"] = [
                        peer for peer in settings["peers"] if peer != original.peer_addr
                    ]
                elif node == donor:
                    settings["validator_key"] = None
                return settings

            def start(self, *nodes):
                for node in nodes:
                    self.start_app(node)

                def processes_started():
                    self.start_listening_nodes()
                    return all(node in self.nodes for node in nodes)

                until(processes_started, "app sockets and consensus processes")

            def stop_node(self, node):
                stop_processes([self.nodes.pop(node), self.apps.pop(node)])
                self.abci_socket(node).unlink(missing_ok=True)

            def config(self, node):
                return self.run_dir / f"{node.name}.json"

        supervisor = RecoverySupervisor(network, app_binary, binary, runtime)

        def start_signer():
            process = supervisor.spawn(original, "signer", [binary, "signer-serve", *signer_args])
            try:
                until(lambda: signer_ready(Path(signer["socket"])), "signer socket")
                return process
            except BaseException:
                stop_processes([process])
                raise

        def height(node):
            return node_status(node, network.chain_id, True).get("height", 0)

        authority = start_signer()
        try:
            supervisor.start(*network.nodes, donor)
            until(lambda: min(height(node) for node in network.nodes) >= 5, "initial quorum")
            supervisor.stop_node(original)
            old_head = height(witness)
            until(lambda: height(donor) >= old_head + 5, "archive replica to pass the old signer")
            supervisor.stop_node(donor)
            point = native_json(
                app_binary, "--inspect-malachite-lmdb", donor_home / "app/xian/lmdb"
            )
            until(lambda: height(witness) >= point["height"] + 1, "certified successor")
            supervisor.stop_node(witness)
            archive = tmp_path / "recovery.bin"
            anchor = native_json(
                binary,
                "--config",
                supervisor.config(donor),
                "snapshot-export",
                "--witness-config",
                supervisor.config(witness),
                "--output",
                archive,
                "--app-home",
                donor_home / "app",
                "--app-bin",
                app_binary,
            )
            supervisor.start(witness)
            settings = supervisor.node_settings(replacement)
            settings.pop("remote_signer")
            replacement_config = supervisor.config(replacement)
            replacement_config.write_text(json.dumps(settings), encoding="utf-8")
            restored = native_json(
                binary,
                "--config",
                replacement_config,
                "snapshot-restore",
                "--archive",
                archive,
                "--app-home",
                replacement_home / "app",
                "--app-bin",
                app_binary,
                "--height",
                str(anchor["height"]),
                "--block-hash",
                anchor["block_hash"],
                "--app-hash",
                anchor["app_hash"],
                "--sha256",
                anchor["sha256"],
            )
            assert restored == anchor
            assert not (replacement_home / "validator.key").exists()
            assert not (replacement_home / "consensus/consensus.wal").exists()
            supervisor.start(replacement)

            def certified_replacement_proposal():
                tip = height(replacement)
                return any(
                    rpc(replacement.rpc_url, f"commit?height={number}")["signed_header"]["header"][
                        "proposer_address"
                    ]
                    == signer["validator_address"]
                    for number in range(max(anchor["height"] + 1, tip - 8), tip + 1)
                )

            until(certified_replacement_proposal, "replacement to propose a certified block")
            authority.kill()
            authority.wait(timeout=5)
            assert supervisor.nodes[replacement].wait(timeout=12) != 0, (
                replacement_home / "node.log"
            ).read_text()
            authority = start_signer()
            supervisor.start(original)
            assert supervisor.nodes[original].wait(timeout=12) != 0
            assert "behind the certified signing floor" in (original_home / "node.log").read_text()
        finally:
            supervisor.cleanup()
            stop_processes([authority])
