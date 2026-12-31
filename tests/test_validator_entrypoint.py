"""Exercise the native image entrypoint with local child processes."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent

import pytest

ENTRY = Path(__file__).parents[1] / "docker/malachite/run-validator.sh"


def executable(path, code):
    path.write_text(f"#!{sys.executable}\n" + dedent(code))
    path.chmod(0o700)


@pytest.fixture
def home(monkeypatch):
    # Keep socket paths below the Unix domain socket limit on macOS too.
    with TemporaryDirectory(prefix="validator ", dir="/tmp") as name:
        monkeypatch.setenv("PATH", name + os.pathsep + os.environ["PATH"])
        monkeypatch.setenv("XIAN_VALIDATOR_HOME", name)
        root = Path(name)
        (root / "app").mkdir()
        yield root


def run(*args):
    return subprocess.run(["bash", ENTRY, *args], capture_output=True, timeout=5, text=True)


@pytest.mark.parametrize(
    "operation",
    [
        "init",
        "init-snapshot",
        "inspect-app",
        "keygen",
        "peer-keygen",
        "signer-keygen",
        "signer-init",
        "signer-serve",
        "check-config",
        "inspect-store",
        "checkpoint-export",
        "snapshot-witness",
    ],
)
def test_one_shot(home, operation):
    code = "import json, sys\nprint(json.dumps(sys.argv[1:]))"
    if operation in {"init", "init-snapshot", "inspect-app"}:
        executable(home / "xian-replay", code)
        result = run(operation)
        if operation == "inspect-app":
            expected = ["--inspect-malachite-lmdb", str(home / "app/xian/lmdb")]
        else:
            expected = [operation, str(home / "genesis.json"), str(home / "app")]
    else:
        executable(home / "xian-malachite", code)
        expected = [operation, "--output", "a b"]
        result = run(*expected)
        if operation in {"check-config", "inspect-store", "checkpoint-export", "snapshot-witness"}:
            expected = ["--config", str(home / "node.json"), *expected]
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected


@pytest.mark.parametrize(
    "args", [("init", "extra"), ("init-snapshot", "extra"), ("inspect-app", "extra"), ("unknown",)]
)
def test_unsupported_commands(home, args):
    result = run(*args)
    assert result.returncode == 2 and result.stderr


@pytest.mark.parametrize(
    ("operation", "args"),
    [
        ("snapshot-export", ["--output", "a b", "--witness", "w"]),
        ("snapshot-restore", ["--archive", "a b", "--height", "30"]),
    ],
)
def test_snapshot_checks_home_before_running_node(home, monkeypatch, operation, args):
    executable(
        home / "xian-replay",
        """
        import os, sys
        from pathlib import Path
        app = Path(os.environ["XIAN_VALIDATOR_HOME"]) / "app"
        assert sys.argv[1:] == ["check-home", str(app)]
        sys.exit(int(os.environ.get("HOME_STATUS", "0")))
        """,
    )
    executable(home / "xian-malachite", "import json, sys\nprint(json.dumps(sys.argv[1:]))")
    result = run(operation, *args)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        "--config",
        str(home / "node.json"),
        operation,
        "--app-home",
        str(home / "app"),
        "--app-bin",
        "xian-replay",
        *args,
    ]
    monkeypatch.setenv("HOME_STATUS", "16")
    refused = run(operation, *args)
    assert refused.returncode == 16
    assert not refused.stdout


@pytest.fixture
def services(home):
    if subprocess.run(
        ["bash", "-c", "(( BASH_VERSINFO[0]*100 + BASH_VERSINFO[1] >= 501 ))"]
    ).returncode:
        pytest.skip("Container service lifecycle tests require Bash 5.1 or later for wait -p")
    executable(
        home / "xian-replay",
        """
        import os, signal, socket, sys, time
        from pathlib import Path
        _, mode, directory = sys.argv
        assert mode == "serve"
        app = Path(directory)
        (app / "pid").write_text(str(os.getpid()))
        if os.getenv("FAIL_OPEN"):
            sys.exit(int(os.getenv("APP_STATUS", "9")))
        sock = app / "replay.sock"
        if sock.is_socket():
            sock.unlink()
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(sock))
        listener.listen()
        conn, _ = listener.accept()
        if os.getenv("FAIL_APP"):
            sys.exit(int(os.getenv("APP_STATUS", "7")))
        if os.getenv("PROTOCOL_STOP"):
            # A stopping application closes its socket before it exits.
            conn.close()
            listener.close()
            time.sleep(float(os.environ["PROTOCOL_STOP"]))
            sys.exit(86)
        if os.getenv("STOP_NODE"):
            signal.pause()
        conn.recv(1)
    """,
    )
    executable(
        home / "xian-malachite",
        """
        import json, os, signal, socket, sys, time
        from pathlib import Path
        _, flag, config, *args = sys.argv
        assert flag == "--config"
        if args == ["check-config"]:
            print("config")
            sys.exit(4 if os.getenv("FAIL_CONFIG") else 0)
        root = Path(config).parent
        # Connecting can trigger immediate shutdown. Publish a complete PID first.
        marker = root / "pid.tmp"
        marker.write_text(str(os.getpid()))
        marker.replace(root / "pid")
        sock = socket.socket(socket.AF_UNIX)
        sock.connect(str(root / "app/replay.sock"))
        if args:
            if args[0] == "checkpoint-restore":
                assert os.environ["TMPDIR"] == str(root)
            print(json.dumps(args))
            sys.exit(int(os.getenv("ADMIN_STATUS", "0")))
        if os.getenv("STOP_NODE"):
            sys.exit(0)
        if os.getenv("PROTOCOL_STOP"):
            sock.recv(1)
            sys.exit(1)
        if os.getenv("DISCONNECT"):
            sock.close()
            if os.environ["DISCONNECT"] == "error":
                time.sleep(0.2)
                print("signing history rejected", file=sys.stderr)
                sys.exit(23)
        signal.pause()
    """,
    )
    return home


def check_stopped(home):
    for path in home.rglob("pid"):
        with pytest.raises(ProcessLookupError):
            os.kill(int(path.read_text()), 0)


@pytest.mark.parametrize("command", ["checkpoint-restore", "prune-history"])
def test_admin_command(services, command, monkeypatch):
    args = [command, "--archive", "a b"]
    result = run(*args)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == args
    check_stopped(services)
    monkeypatch.setenv("ADMIN_STATUS", "17")
    assert run(*args).returncode == 17
    check_stopped(services)


@pytest.mark.parametrize(
    ("failure", "code"), [("FAIL_CONFIG", 4), ("FAIL_OPEN", 9), ("FAIL_APP", 7), ("STOP_NODE", 1)]
)
def test_failed_service_stops_both(services, failure, code, monkeypatch):
    stale = services / "app/replay.sock"
    if failure == "FAIL_OPEN":
        with socket.socket(socket.AF_UNIX) as old:
            old.bind(str(stale))
    monkeypatch.setenv(failure, "1")
    result = run()
    assert result.returncode == code, result.stderr
    if failure == "FAIL_OPEN":
        assert stale.is_socket()
    if failure == "FAIL_CONFIG":
        assert not (services / "app/pid").exists()
    if failure in ("FAIL_CONFIG", "FAIL_OPEN"):
        assert not (services / "pid").exists()
    check_stopped(services)


@pytest.mark.parametrize("failure", ["FAIL_OPEN", "FAIL_APP"])
def test_protocol_stop_status_is_propagated(services, monkeypatch, failure):
    monkeypatch.setenv(failure, "1")
    monkeypatch.setenv("APP_STATUS", "86")
    result = run()
    assert result.returncode == 86, result.stderr
    check_stopped(services)


@pytest.mark.parametrize("delay", ["0", "0.3"])
def test_protocol_stop_wins_over_the_node_status(services, monkeypatch, delay):
    # With a delay consensus reports its lost connection before the application exits.
    monkeypatch.setenv("PROTOCOL_STOP", delay)
    result = run()
    assert result.returncode == 86, result.stderr
    check_stopped(services)


@pytest.mark.parametrize(("outcome", "code"), [("error", 23), ("stalled", 1)])
def test_disconnect_preserves_consensus_failure(services, monkeypatch, outcome, code):
    monkeypatch.setenv("DISCONNECT", outcome)
    result = run()
    assert result.returncode == code, result.stderr
    if outcome == "error":
        assert "signing history rejected" in result.stderr
    check_stopped(services)


def test_term_and_restart(services):
    for _ in range(2):
        pid = services / "pid"
        pid.unlink(missing_ok=True)
        with subprocess.Popen(["bash", ENTRY]) as service:
            try:
                end = time.monotonic() + 5
                while not pid.exists() and service.poll() is None and time.monotonic() < end:
                    time.sleep(0.01)
                assert pid.exists()
                service.send_signal(signal.SIGTERM)
                assert service.wait(timeout=5) == 0
            finally:
                if service.poll() is None:
                    service.kill()
        check_stopped(services)
