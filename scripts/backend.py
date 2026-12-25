#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Literal

import malachite_localnet as localnet
import native_intentkit
from localnet_e2e_phases import DEFAULT_PORT_OFFSET, DEFAULT_SUITE, SUITES
from localnet_e2e_support import parse_json_stdout
from stack_backend.request import (
    args_from_backend_request,
    read_backend_request,
)

STACK_DIR = Path(__file__).resolve().parent.parent
LOCALNET_DEX_BOOTSTRAP_SCRIPT = STACK_DIR / "scripts" / "localnet-dex-bootstrap.py"
LOCALNET_E2E_SCRIPT = STACK_DIR / "scripts" / "localnet-e2e.py"
STACK_UV_PYTHON = "3.14"


def resolve_repo_dir(name: str, env_var: str, *, override: str | None = None) -> Path:
    explicit = override or os.environ.get(env_var)
    if explicit:
        return Path(explicit).expanduser().resolve()
    return (STACK_DIR.parent / name).resolve()


def format_subprocess_error(exc: subprocess.CalledProcessError) -> str:
    command = exc.cmd
    if isinstance(command, (list, tuple)):
        command_str = " ".join(str(part) for part in command)
    else:
        command_str = str(command)

    lines = [f"command failed with exit code {exc.returncode}: {command_str}"]
    stdout = (exc.stdout or "").strip()
    stderr = (exc.stderr or "").strip()
    if stdout:
        lines.append("")
        lines.append("stdout:")
        lines.append(stdout)
    if stderr:
        lines.append("")
        lines.append("stderr:")
        lines.append(stderr)
    return "\n".join(lines)


def run_python_script(
    script_path: Path,
    *args: str,
    capture_output: bool = False,
    uv_project: Path | None = None,
    uv_with: list[str | Path] | None = None,
    uv_python: str | None = None,
    uv_lock_mode: Literal["locked", "frozen"] | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(script_path), *args]
    if uv_project is not None:
        cmd = [
            "uv",
            "run",
            "--project",
            str(uv_project),
        ]
        if uv_lock_mode is not None:
            cmd.append(f"--{uv_lock_mode}")
        if uv_with is not None:
            for dependency in uv_with:
                cmd.extend(["--with", str(dependency)])
        if uv_python is not None:
            cmd.extend(["--python", uv_python])
        cmd.extend(["python3", str(script_path), *args])
    return subprocess.run(
        cmd,
        cwd=STACK_DIR,
        check=True,
        capture_output=capture_output,
        text=True,
    )


def given_options(**values: str | None) -> list[str]:
    """``--name value`` for each value given, in order (``dex_bundle`` -> ``--dex-bundle``)."""
    return [
        argument
        for name, value in values.items()
        if value is not None
        for argument in (f"--{name.replace('_', '-')}", value)
    ]


def backend_localnet_dex_bootstrap(
    *,
    deploy_helper: bool,
    seed_demo_pool: bool,
    top_up_liquidity: bool,
    emit_test_swap: bool,
    demo_token_contract: str,
    demo_lp_contract: str,
    rpc_url: str | None,
    chain_id: str | None,
    deployer_key_file: str | None,
    dex_bundle: str | None,
    dex_contracts_dir: str | None,
    liquidity_currency_amount: float,
    liquidity_demo_token_amount: float,
) -> dict:
    script_args = [
        "--json-only",
        "--deploy-helper" if deploy_helper else "--no-deploy-helper",
        "--seed-demo-pool" if seed_demo_pool else "--no-seed-demo-pool",
        "--top-up-liquidity" if top_up_liquidity else "--no-top-up-liquidity",
        "--emit-test-swap" if emit_test_swap else "--no-emit-test-swap",
        "--demo-token-contract",
        demo_token_contract,
        "--demo-lp-contract",
        demo_lp_contract,
        "--liquidity-currency-amount",
        str(liquidity_currency_amount),
        "--liquidity-demo-token-amount",
        str(liquidity_demo_token_amount),
    ]
    script_args += given_options(
        dex_bundle=dex_bundle,
        dex_contracts_dir=dex_contracts_dir,
        rpc_url=rpc_url,
        chain_id=chain_id,
        deployer_key_file=deployer_key_file,
    )
    return run_dex_bootstrap_script(script_args)


def run_dex_bootstrap_script(script_args: list[str]) -> dict:
    """Run localnet-dex-bootstrap.py with xian-py's environment; its JSON report."""
    try:
        result = run_python_script(
            LOCALNET_DEX_BOOTSTRAP_SCRIPT,
            *script_args,
            capture_output=True,
            uv_project=resolve_repo_dir("xian-py", "XIAN_PY_DIR"),
            uv_python=STACK_UV_PYTHON,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise RuntimeError(f"localnet-dex-bootstrap failed: {detail}") from exc

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"localnet-dex-bootstrap returned invalid JSON: {result.stdout}"
        ) from exc
    if result.stderr:
        payload["stderr"] = result.stderr
    return payload


def backend_localnet_e2e(
    *,
    build: bool,
    nodes: int,
    genesis_network: str,
    bds_node_index: int,
    port_offset: int,
    seed: str,
    log_level: str,
    rpc_timeout_seconds: float,
    state_sample_nodes: int,
    app_hash_window: int,
    receipt_workers: int,
    periodic_rounds: int,
    periodic_interval_seconds: float,
    burst_counter_ops: int,
    dex_rounds: int,
    transfer_fanout_ops: int,
    contract_heavy_ops: int,
    throughput_wallet_count: int,
    throughput_submit_workers: int,
    contract_heavy_rounds: int,
    intentkit_x402: bool,
    invariant_rounds: int = 48,
    suite: str = DEFAULT_SUITE,
) -> dict:
    args = [
        "--suite",
        suite,
        "--nodes",
        str(nodes),
        "--genesis-network",
        genesis_network,
        "--bds-node-index",
        str(bds_node_index),
        "--seed",
        seed,
        "--port-offset",
        str(port_offset),
        "--log-level",
        log_level,
        "--rpc-timeout-seconds",
        str(rpc_timeout_seconds),
        "--state-sample-nodes",
        str(state_sample_nodes),
        "--app-hash-window",
        str(app_hash_window),
        "--receipt-workers",
        str(receipt_workers),
        "--invariant-rounds",
        str(invariant_rounds),
        "--periodic-rounds",
        str(periodic_rounds),
        "--periodic-interval-seconds",
        str(periodic_interval_seconds),
        "--burst-counter-ops",
        str(burst_counter_ops),
        "--dex-rounds",
        str(dex_rounds),
        "--transfer-fanout-ops",
        str(transfer_fanout_ops),
        "--contract-heavy-ops",
        str(contract_heavy_ops),
        "--throughput-wallet-count",
        str(throughput_wallet_count),
        "--throughput-submit-workers",
        str(throughput_submit_workers),
        "--contract-heavy-rounds",
        str(contract_heavy_rounds),
        "--intentkit-x402" if intentkit_x402 else "--no-intentkit-x402",
        "--build" if build else "--no-build",
    ]
    try:
        result = run_python_script(
            LOCALNET_E2E_SCRIPT,
            *args,
            capture_output=True,
            uv_project=STACK_DIR,
            uv_lock_mode="frozen",
            uv_python=STACK_UV_PYTHON,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise RuntimeError(f"localnet-e2e failed: {detail}") from exc

    payload = parse_json_stdout(result.stdout, label="localnet-e2e")
    if not isinstance(payload, dict):
        raise RuntimeError("localnet-e2e returned a non-object summary")
    return payload


def backend_malachite_localnet_init(args: argparse.Namespace, home: Path) -> dict:
    abci = resolve_repo_dir("xian-abci", "XIAN_ABCI_DIR", override=args.abci_dir)
    configs = resolve_repo_dir("xian-configs", "XIAN_CONFIGS_DIR", override=args.configs_dir)
    wallet_sdk = None
    if args.genesis_profile.requires_hybrid_accounts:
        wallet_sdk = [f"{resolve_repo_dir('xian-py', 'XIAN_PY_DIR')}[hybrid]"]
    result = run_python_script(
        STACK_DIR / "scripts" / "malachite_localnet_init.py",
        str(home),
        args.chain_id,
        str(args.nodes),
        str(args.port_offset),
        str(configs),
        "--genesis-profile",
        str(args.genesis_profile),
        capture_output=True,
        uv_project=abci,
        uv_with=wallet_sdk,
        uv_lock_mode="locked",
        uv_python=STACK_UV_PYTHON,
    )
    return parse_json_stdout(result.stdout, label="malachite-localnet-init")


def backend_malachite_localnet(args: argparse.Namespace) -> dict:
    home = Path(args.home).expanduser().resolve()
    if args.malachite_action == "init":
        return backend_malachite_localnet_init(args, home)

    network = localnet.Localnet.load(home)
    if args.malachite_action == "start":
        abci = resolve_repo_dir("xian-abci", "XIAN_ABCI_DIR", override=args.abci_dir)
        native_intentkit.check_start(network, args)
        result = localnet.start(
            network,
            app_bin=localnet.find_binary(args.app_bin, abci / ".venv/bin/xian-abci", "xian-abci"),
            node_bin=localnet.find_binary(
                args.node_bin,
                localnet.release_binary(abci, cargo_cwd=STACK_DIR),
                "xian-malachite",
            ),
            timeout_seconds=args.timeout_seconds,
        )
        if args.intentkit:
            try:
                result.update(native_intentkit.start(network, args))
            except BaseException:
                localnet.stop(network)
                raise
        return result
    if args.malachite_action == "stop":
        try:
            stopped = native_intentkit.stop(network)
        finally:
            result = localnet.stop(network)
        return result | stopped
    if args.malachite_action == "logs":
        return localnet.logs(network, args.node, args.lines)
    return network.status(running=localnet.is_running(network)) | native_intentkit.status(network)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stable machine-readable backend control surface for xian-stack"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    localnet_dex_bootstrap = subparsers.add_parser("localnet-dex-bootstrap")
    localnet_dex_bootstrap.add_argument(
        "--deploy-helper",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    localnet_dex_bootstrap.add_argument(
        "--seed-demo-pool",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    localnet_dex_bootstrap.add_argument(
        "--top-up-liquidity",
        action=argparse.BooleanOptionalAction,
        default=False,
    )
    localnet_dex_bootstrap.add_argument(
        "--emit-test-swap",
        action=argparse.BooleanOptionalAction,
        default=False,
    )
    localnet_dex_bootstrap.add_argument(
        "--demo-token-contract",
        default="con_dex_demo_token",
    )
    localnet_dex_bootstrap.add_argument(
        "--demo-lp-contract",
        default="con_dex_demo_lp",
    )
    localnet_dex_bootstrap.add_argument("--rpc-url")
    localnet_dex_bootstrap.add_argument("--chain-id")
    localnet_dex_bootstrap.add_argument(
        "--deployer-key-file",
        help=(
            "file holding the deployer's private key (never pass a key itself on the "
            "command line); default: XIAN_DEX_DEPLOYER_PRIVATE_KEY or the local stack keys"
        ),
    )
    localnet_dex_bootstrap.add_argument("--dex-bundle")
    localnet_dex_bootstrap.add_argument("--dex-contracts-dir")
    localnet_dex_bootstrap.add_argument(
        "--liquidity-currency-amount",
        type=float,
        default=10_000.0,
    )
    localnet_dex_bootstrap.add_argument(
        "--liquidity-demo-token-amount",
        type=float,
        default=10_000.0,
    )

    localnet_e2e = subparsers.add_parser("localnet-e2e")
    localnet_e2e.add_argument("--suite", choices=tuple(SUITES), default=DEFAULT_SUITE)
    localnet_e2e.add_argument(
        "--build",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    localnet_e2e.add_argument(
        "--nodes",
        type=int,
        default=5,
    )
    localnet_e2e.add_argument(
        "--genesis-network",
        default="local",
    )
    localnet_e2e.add_argument(
        "--bds-node-index",
        type=int,
        default=0,
    )
    localnet_e2e.add_argument(
        "--port-offset",
        type=int,
        default=DEFAULT_PORT_OFFSET,
    )
    localnet_e2e.add_argument(
        "--seed",
        default="xian-localnet-testnet-e2e-v1",
    )
    localnet_e2e.add_argument(
        "--log-level",
        default="INFO",
    )
    localnet_e2e.add_argument(
        "--rpc-timeout-seconds",
        type=float,
        default=180.0,
    )
    localnet_e2e.add_argument(
        "--state-sample-nodes",
        type=int,
        default=5,
    )
    localnet_e2e.add_argument(
        "--app-hash-window",
        type=int,
        default=5,
    )
    localnet_e2e.add_argument(
        "--receipt-workers",
        type=int,
        default=24,
    )
    localnet_e2e.add_argument("--invariant-rounds", type=int, default=48)
    localnet_e2e.add_argument(
        "--periodic-rounds",
        type=int,
        default=8,
    )
    localnet_e2e.add_argument(
        "--periodic-interval-seconds",
        type=float,
        default=0.35,
    )
    localnet_e2e.add_argument(
        "--burst-counter-ops",
        type=int,
        default=260,
    )
    localnet_e2e.add_argument(
        "--dex-rounds",
        type=int,
        default=8,
    )
    localnet_e2e.add_argument(
        "--transfer-fanout-ops",
        type=int,
        default=160,
    )
    localnet_e2e.add_argument(
        "--contract-heavy-ops",
        type=int,
        default=96,
    )
    localnet_e2e.add_argument(
        "--throughput-wallet-count",
        type=int,
        default=16,
    )
    localnet_e2e.add_argument(
        "--throughput-submit-workers",
        type=int,
        default=32,
    )
    localnet_e2e.add_argument(
        "--contract-heavy-rounds",
        type=int,
        default=32,
    )
    localnet_e2e.add_argument(
        "--intentkit-x402",
        action=argparse.BooleanOptionalAction,
        default=False,
    )
    localnet.add_localnet_commands(subparsers, default_home=STACK_DIR / ".malachite-localnet")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if argv[:1] == ["--request-json"]:
        if len(argv) != 2:
            raise ValueError("--request-json requires '-' or a JSON file path")
        args = args_from_backend_request(
            parser,
            read_backend_request(argv[1]),
        )
    else:
        args = parser.parse_args(argv)

    if hasattr(args, "malachite_action"):
        payload = backend_malachite_localnet(args)
    elif args.command == "localnet-dex-bootstrap":
        payload = backend_localnet_dex_bootstrap(
            deploy_helper=args.deploy_helper,
            seed_demo_pool=args.seed_demo_pool,
            top_up_liquidity=args.top_up_liquidity,
            emit_test_swap=args.emit_test_swap,
            demo_token_contract=args.demo_token_contract,
            demo_lp_contract=args.demo_lp_contract,
            rpc_url=args.rpc_url,
            chain_id=args.chain_id,
            deployer_key_file=args.deployer_key_file,
            dex_bundle=args.dex_bundle,
            dex_contracts_dir=args.dex_contracts_dir,
            liquidity_currency_amount=args.liquidity_currency_amount,
            liquidity_demo_token_amount=args.liquidity_demo_token_amount,
        )
    elif args.command == "localnet-e2e":
        payload = backend_localnet_e2e(
            suite=args.suite,
            build=args.build,
            nodes=args.nodes,
            genesis_network=args.genesis_network,
            bds_node_index=args.bds_node_index,
            port_offset=args.port_offset,
            seed=args.seed,
            log_level=args.log_level,
            rpc_timeout_seconds=args.rpc_timeout_seconds,
            state_sample_nodes=args.state_sample_nodes,
            app_hash_window=args.app_hash_window,
            receipt_workers=args.receipt_workers,
            invariant_rounds=args.invariant_rounds,
            periodic_rounds=args.periodic_rounds,
            periodic_interval_seconds=args.periodic_interval_seconds,
            burst_counter_ops=args.burst_counter_ops,
            dex_rounds=args.dex_rounds,
            transfer_fanout_ops=args.transfer_fanout_ops,
            contract_heavy_ops=args.contract_heavy_ops,
            throughput_wallet_count=args.throughput_wallet_count,
            throughput_submit_workers=args.throughput_submit_workers,
            contract_heavy_rounds=args.contract_heavy_rounds,
            intentkit_x402=args.intentkit_x402,
        )
    else:
        raise ValueError(f"unsupported command: {args.command}")

    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(format_subprocess_error(exc), file=sys.stderr)
        raise SystemExit(1) from exc
    except (RuntimeError, ValueError, TimeoutError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
