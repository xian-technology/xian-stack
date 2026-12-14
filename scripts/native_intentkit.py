"""Optional IntentKit lifecycle for a native Malachite development home."""

import argparse
import hashlib
import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path

from intentkit_backend import (
    default_intentkit_s3_port,
    ensure_intentkit_env,
    get_intentkit_status,
    intentkit_endpoints,
    require_intentkit_repo,
    run_intentkit_compose,
    start_intentkit_runtime,
    stop_intentkit_runtime,
)
from malachite_localnet import LOOPBACK, Localnet

_CHECK_RPC = """
import json
import os
import sys
import urllib.request

with urllib.request.urlopen(os.environ["XIAN_LOCALNET_RPC_URL"] + "/status", timeout=5) as response:
    info = json.load(response)["result"]["node_info"]
if info["id"] != sys.argv[1] or info["network"] != os.environ["XIAN_LOCALNET_CHAIN_ID"]:
    sys.exit("Unexpected localnet RPC identity")
"""


def _state(network: Localnet) -> Path:
    return network.home / "intentkit" / "ports.json"


def _ports(args: argparse.Namespace) -> dict[str, int]:
    ports = dict(frontend_port=args.intentkit_port, api_port=args.intentkit_api_port)
    ports["s3_port"] = int(
        os.environ.get("XIAN_INTENTKIT_S3_PORT") or default_intentkit_s3_port(**ports)
    )
    if len(set(ports.values())) != 3 or not all(0 < p <= 65535 for p in ports.values()):
        raise ValueError("IntentKit requires three distinct ports between 1 and 65535")
    return ports


def check_start(network: Localnet, args: argparse.Namespace) -> None:
    if _state(network).exists():
        raise ValueError("Stop the existing IntentKit localnet before starting it again")
    if args.intentkit:
        require_intentkit_repo()
        _ports(args)


def _environment(network: Localnet, ports: dict[str, int]) -> dict[str, str]:
    identity = f"{network.home}:{network.nodes[0].peer_id}"
    suffix = hashlib.sha256(identity.encode()).hexdigest()[:16]
    return {
        **os.environ,
        "XIAN_INTENTKIT_PROJECT_NAME": f"xian-localnet-ik-{suffix}",
        "XIAN_INTENTKIT_ENV_FILE": str(_state(network).with_name("stack.env")),
        "XIAN_INTENTKIT_HOST": LOOPBACK,
        "XIAN_INTENTKIT_PUBLIC_HOST": LOOPBACK,
        "XIAN_INTENTKIT_PORT": str(ports["frontend_port"]),
        "XIAN_INTENTKIT_API_PORT": str(ports["api_port"]),
        "XIAN_INTENTKIT_S3_PORT": str(ports["s3_port"]),
        "XIAN_INTENTKIT_RUNTIME": "linux" if sys.platform == "linux" else "desktop",
        "XIAN_INTENTKIT_RELEASE": os.environ.get("XIAN_INTENTKIT_RELEASE", "local"),
    }


def _linux_dependencies(env: dict[str, str]) -> None:
    run_intentkit_compose("up", "--wait", "-d", "db", "redis", "rustfs", env=env)
    for service in ("db", "redis", "rustfs"):
        result = run_intentkit_compose(
            "exec", "-T", service, "hostname", "-i", capture_output=True, env=env
        )
        addresses = [ipaddress.ip_address(a) for a in result.stdout.split()]
        env[f"INTENTKIT_{service.upper()}_IP"] = str(next(a for a in addresses if a.version == 4))


def start(network: Localnet, args: argparse.Namespace) -> dict:
    ports = _ports(args)
    env = _environment(network, ports)
    node = network.nodes[0]
    linux = env["XIAN_INTENTKIT_RUNTIME"] == "linux"
    env["XIAN_INTENTKIT_RPC_URL"] = (
        node.rpc_url if linux else f"http://host.docker.internal:{node.rpc_port}"
    )
    endpoints = ensure_intentkit_env(
        network_id="xian-localnet",
        chain_id=network.chain_id,
        rpc_status_url=node.rpc_url,
        bind_host=LOOPBACK,
        env=env,
        frontend_port=ports["frontend_port"],
        api_port=ports["api_port"],
    )
    _state(network).write_text(json.dumps(ports), encoding="utf-8")
    try:
        if linux:
            _linux_dependencies(env)
        result = start_intentkit_runtime(env=env)
        # Verify the route from the SDK's network namespace before reporting success.
        run_intentkit_compose(
            "exec",
            "-T",
            "api",
            "python3",
            "-I",
            "-c",
            _CHECK_RPC,
            node.peer_id,
            env=env,
        )
        return endpoints | result
    except BaseException:
        stop(network)
        raise


def _active_ports(network: Localnet) -> dict[str, int] | None:
    try:
        data = json.loads(_state(network).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return {key: int(data[key]) for key in ("frontend_port", "api_port", "s3_port")}


def status(network: Localnet) -> dict:
    ports = _active_ports(network)
    if not ports:
        return {}
    endpoints = intentkit_endpoints(bind_host=LOOPBACK, **ports)
    try:
        return endpoints | get_intentkit_status(env=_environment(network, ports))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return endpoints | {"intentkit_running": False, "intentkit_error": str(exc)}


def stop(network: Localnet) -> dict:
    ports = _active_ports(network)
    if not ports:
        return {}
    result = stop_intentkit_runtime(env=_environment(network, ports))
    _state(network).unlink(missing_ok=True)
    return result
