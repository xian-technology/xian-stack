"""Keep a native Malachite localnet alive between backend invocations."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Collection
from pathlib import Path

import native_intentkit
from malachite_localnet import CONTROL, POLL_INTERVAL, Localnet, Node


class Supervisor:
    # Open files every child keeps open for as long as it lives.
    child_fds: tuple[int, ...] = ()

    def __init__(self, network: Localnet, app_bin: Path, node_bin: Path, run_dir: Path):
        self.network = network
        self.app_bin = app_bin
        self.node_bin = node_bin
        self.run_dir = run_dir
        self.apps: dict[Node, subprocess.Popen] = {}
        self.nodes: dict[Node, subprocess.Popen] = {}
        self.stopping = False

    def stop(self, _signum: int, _frame: object) -> None:
        self.stopping = True

    def abci_socket(self, node: Node) -> Path:
        return self.run_dir / f"{node.index}.sock"

    def log_file(self, node: Node, role: str) -> Path:
        return self.network.node_home(node) / f"{role}.log"

    def spawn(
        self, node: Node, role: str, cmd: list[str | Path], *, env: dict | None = None
    ) -> subprocess.Popen:
        home = self.network.node_home(node)
        with self.log_file(node, role).open("ab") as log:
            return subprocess.Popen(
                cmd,
                cwd=home,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                pass_fds=self.child_fds,
            )

    def app_binary(self, node: Node) -> Path:
        return self.app_bin

    def start_app(self, node: Node) -> None:
        self.apps[node] = self.spawn(
            node,
            "app",
            [
                self.app_binary(node),
                "--malachite-home",
                self.network.node_home(node) / "app",
                "--socket",
                self.abci_socket(node),
            ],
        )

    def start_apps(self) -> None:
        for node in self.network.nodes:
            self.start_app(node)

    def node_settings(self, node: Node) -> dict:
        return self.network.node_config(node, self.abci_socket(node))

    def start_listening_nodes(self) -> None:
        for node, app in self.apps.items():
            if node in self.nodes:
                continue
            if app.poll() is not None:
                raise RuntimeError(
                    f"{node.name} application exited before consensus startup."
                    f" See {self.log_file(node, 'app')}"
                )
            abci_socket = self.abci_socket(node)
            if not abci_socket.is_socket():
                continue
            config = self.run_dir / f"{node.name}.json"
            settings = self.node_settings(node)
            config.write_text(json.dumps(settings), encoding="utf-8")
            self.nodes[node] = self.spawn(node, "node", [self.node_bin, "--config", config])

    def run(self, control: socket.socket) -> None:
        self.start_apps()
        while not self.stopping:
            self.start_listening_nodes()
            self.check_children()
            if shutdown_requested(control):
                self.stopping = True

    def check_children(self) -> None:
        children = (("application", "app", self.apps), ("consensus", "node", self.nodes))
        for role, log, processes in children:
            for node, process in processes.items():
                if (status := process.poll()) is not None:
                    raise RuntimeError(
                        f"{node.name} {role} exited with status {status}."
                        f" See {self.log_file(node, log)}"
                    )

    def cleanup(self) -> None:
        stop_processes(self.nodes.values())
        stop_processes(self.apps.values())


def shutdown_requested(control: socket.socket) -> bool:
    try:
        conn, _ = control.accept()
        with conn:
            conn.settimeout(POLL_INTERVAL)
            return conn.recv(4) == b"stop"
    except TimeoutError:
        return False


def stop_processes(processes: Collection[subprocess.Popen]) -> None:
    for process in processes:
        if process.poll() is None:
            process.terminate()
    deadline = time.monotonic() + 5.0
    for process in processes:
        try:
            process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def serve(network: Localnet, app_bin: Path, node_bin: Path, lock: int) -> None:
    # Unix socket names are limited to roughly 100 bytes on Linux and macOS.
    with tempfile.TemporaryDirectory(prefix="xian-mal-", dir="/tmp") as directory:
        run_dir = Path(directory)
        control_path = run_dir / "control.sock"
        state_file = network.home / CONTROL
        state_tmp = state_file.with_suffix(".tmp")
        supervisor = Supervisor(network, app_bin, node_bin, run_dir)
        # A killed supervisor cannot stop its children. They hold the lock with
        # it, so the localnet counts as running and stop can end the group.
        supervisor.child_fds = (lock,)
        signal.signal(signal.SIGTERM, supervisor.stop)
        signal.signal(signal.SIGINT, supervisor.stop)
        with socket.socket(socket.AF_UNIX) as control:
            control.bind(str(control_path))
            control.listen()
            control.settimeout(POLL_INTERVAL)
            state = {"socket": str(control_path), "process_group": os.getpgrp()}
            state_tmp.write_text(json.dumps(state), encoding="utf-8")
            state_tmp.replace(state_file)
            try:
                supervisor.run(control)
            finally:
                supervisor.cleanup()
                state_file.unlink(missing_ok=True)
                # A child may fail without the operator invoking localnet stop.
                native_intentkit.stop(network)


if __name__ == "__main__":
    home_arg, app_arg, node_arg, lock_arg = sys.argv[1:]
    try:
        serve(Localnet.load(Path(home_arg)), Path(app_arg), Path(node_arg), int(lock_arg))
    finally:
        os.close(int(lock_arg))
