"""Exit statuses of the integrated image entrypoint, with local child processes."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent

import pytest

ENTRY = Path(__file__).parents[1] / "docker/malachite/run-node.sh"
PROTOCOL_STOP = 86


def executable(path, code):
    path.write_text(f"#!{sys.executable}\n" + dedent(code))
    path.chmod(0o700)


@pytest.fixture
def services(monkeypatch):
    if subprocess.run(
        ["bash", "-c", "(( BASH_VERSINFO[0]*100 + BASH_VERSINFO[1] >= 501 ))"]
    ).returncode:
        pytest.skip("Container service lifecycle tests require Bash 5.1 or later for wait -p")
    # Keep socket paths below the Unix domain socket limit on macOS too.
    with TemporaryDirectory(prefix="node ", dir="/tmp") as name:
        root = Path(name)
        monkeypatch.setenv("PATH", name + os.pathsep + os.environ["PATH"])
        monkeypatch.setenv("XIAN_NODE_HOME", name)
        monkeypatch.setenv("XIAN_NODE_SOCKET", str(root / "run/app.sock"))
        executable(
            root / "xian-abci",
            """
            import os, socket, sys, time
            _, home_flag, home, socket_flag, path = sys.argv
            assert (home_flag, socket_flag) == ("--malachite-home", "--socket")
            if os.getenv("APP_EXIT_EARLY"):
                sys.exit(int(os.environ["APP_EXIT_EARLY"]))
            listener = socket.socket(socket.AF_UNIX)
            listener.bind(path)
            listener.listen()
            conn, _ = listener.accept()
            if os.getenv("APP_STOP"):
                # A stopping application closes its socket before it exits.
                conn.close()
                listener.close()
                time.sleep(float(os.getenv("APP_STOP_DELAY", "0")))
                sys.exit(int(os.environ["APP_STOP"]))
            conn.recv(1)
            """,
        )
        executable(
            root / "xian-malachite",
            """
            import os, signal, socket, sys
            _, flag, config, *args = sys.argv
            assert flag == "--config"
            if args == ["check-config"]:
                sys.exit(0)
            sock = socket.socket(socket.AF_UNIX)
            sock.connect(os.environ["XIAN_NODE_SOCKET"])
            if os.getenv("NODE_FAILS"):
                sock.close()
                sys.exit(int(os.environ["NODE_FAILS"]))
            if os.getenv("APP_STOP"):
                sock.recv(1)
                sys.exit(1)
            signal.pause()
            """,
        )
        yield root


def run():
    return subprocess.run(["bash", ENTRY], capture_output=True, timeout=10, text=True)


def test_protocol_stop_before_the_socket_is_propagated(services, monkeypatch):
    monkeypatch.setenv("APP_EXIT_EARLY", str(PROTOCOL_STOP))
    result = run()
    assert result.returncode == PROTOCOL_STOP, result.stderr
    assert "did not open its Unix socket" not in result.stderr


def test_other_startup_failures_keep_their_message(services, monkeypatch):
    monkeypatch.setenv("APP_EXIT_EARLY", "5")
    result = run()
    assert result.returncode == 1
    assert "did not open its Unix socket" in result.stderr


@pytest.mark.parametrize("delay", ["0", "0.3"])
def test_protocol_stop_wins_over_the_node_status(services, monkeypatch, delay):
    # With a delay the node reports its lost connection before the application exits.
    monkeypatch.setenv("APP_STOP", str(PROTOCOL_STOP))
    monkeypatch.setenv("APP_STOP_DELAY", delay)
    result = run()
    assert result.returncode == PROTOCOL_STOP, result.stderr


def test_node_failure_is_kept_when_the_application_ends_cleanly(services, monkeypatch):
    monkeypatch.setenv("NODE_FAILS", "23")
    result = run()
    assert result.returncode == 23, result.stderr
