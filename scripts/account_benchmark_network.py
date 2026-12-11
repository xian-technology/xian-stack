"""Disposable loopback CometBFT nodes for the paid account benchmark."""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

CHAIN_ID = "xian-account-benchmark-local"
NODES = 4


def serve(home: Path):
    from abci.server import ABCIServer
    from xian.app_logging import configure_logging
    from xian.constants import Constants
    from xian.xian_abci import Xian

    class BenchmarkConstants(Constants):
        COMETBFT_HOME = home
        COMETBFT_CONFIG = home / "config/config.toml"
        XIAN_CONFIG = home / "config/xian.toml"
        COMETBFT_GENESIS = home / "config/genesis.json"
        STORAGE_HOME = home / "xian"

    constants = BenchmarkConstants()
    configure_logging(constants)
    app = asyncio.run(Xian.create(constants=constants))
    ABCIServer(app, socket_path=app.cometbft_config["proxy_app"].removeprefix("unix://")).run()


def fixture_genesis(
    workspace,
    suite,
    wallets,
    records,
    *,
    enroll=False,
    node_count=NODES,
    wallet_funding=10000,
    chain_id=CHAIN_ID,
    network_name="local",
    pool_id=None,
):
    from xian.genesis_builder import build_local_network_genesis, hash_state_changes
    from xian.node_setup import generate_validator_material
    from xian.state_root import StateRootCache
    from xian_py.wallet import Wallet

    founder = Wallet()
    validators = []
    for i in range(node_count):
        if suite == "ed25519":
            material = generate_validator_material()
            operator = material["validator_public_key_hex"]
        else:
            material = generate_validator_material(key_type=suite)
            operator = Wallet().public_key
        validators.append(
            dict(
                account_public_key=operator,
                priv_validator_key=material["priv_validator_key"],
                name=f"bench-{i}",
                power=10,
            )
        )
    profile = {}
    if enroll or records:
        registry = records.copy()
        profile = dict(
            account_policy={"version": 1, "transition_chi": 1000, "enrollment_open": True},
            account_records=registry,
        )
    if records and suite == "ml_dsa_65":
        from xian_py.account_master import MasterAccountTransitionDraft

        for address in [founder.public_key, *(v["account_public_key"] for v in validators)]:
            registry[address] = MasterAccountTransitionDraft(chain_id, address, 0).active["record"]
        profile = dict(
            account_policy={"version": 2, "transition_chi": 1000}, account_records=registry
        )
    genesis = build_local_network_genesis(
        chain_id=chain_id,
        founder_private_key=founder.private_key,
        validators=validators,
        contracts_dir=workspace / "xian-configs/contracts",
        network=network_name,
        **(
            {"runtime_features": {"zk": False, "matrict": True}, "matrict_pool_id": pool_id}
            if pool_id
            else {"runtime_features": {"zk": False}}
        ),
        fee_policy={"tx_fee_mode": "paid_metered"},
        **profile,
    )
    if genesis["consensus_params"]["validator"]["pub_key_types"] != [suite]:
        raise ValueError("genesis does not require the requested validator suite")
    state = genesis["abci_genesis"]
    entries = {e["key"]: e["value"] for e in state["genesis"]}
    if entries["__fee_policy"]["tx_fee_mode"] != "paid_metered":
        raise ValueError("expected paid metering")
    donor = "currency.balances:" + founder.public_key
    for wallet in wallets:
        entries[donor] -= wallet_funding
        entries["currency.balances:" + wallet.public_key] = wallet_funding
    if entries[donor] < 0:
        raise ValueError("benchmark funding exceeds the founder balance")
    state["genesis"] = [{"key": k, "value": v} for k, v in sorted(entries.items())]
    genesis["app_hash"] = state["hash"] = StateRootCache(entries.items()).root_hash.hex()
    if state["origin"]["sender"]:
        state["origin"]["signature"] = founder.sign_msg(hash_state_changes(state["genesis"]))
    return genesis, validators


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@contextmanager
def network(
    workspace,
    binary,
    suite,
    wallets,
    records,
    base_port,
    directory,
    *,
    enroll=False,
    propose_timeout_ms=1000,
):
    genesis, validators = fixture_genesis(workspace, suite, wallets, records, enroll=enroll)
    with genesis_network(
        binary, genesis, validators, base_port, directory, propose_timeout_ms
    ) as processes:
        yield processes


@contextmanager
def genesis_network(
    binary,
    genesis,
    validators,
    base_port,
    directory,
    propose_timeout_ms=1000,
    *,
    simulation_enabled=False,
):
    from xian.node_setup import (
        MetricsOptions,
        NodeConfigOptions,
        SimulationOptions,
        build_node_key,
        materialize_cometbft_home,
        render_node_configs,
    )

    node_keys = [build_node_key() for _ in validators]
    with TemporaryDirectory(prefix="xian-pq-", dir="/tmp") as tmp, ExitStack() as stack:
        sockets = Path(tmp)
        processes = []
        for i, validator in enumerate(validators):
            p2p = base_port + 2 * i
            peers = tuple(
                f"{key['node_id'].lower()}@127.0.0.1:{base_port + 2 * j}"
                for j, key in enumerate(node_keys)
                if j != i
            )
            home = directory / f"node-{i}"
            config = render_node_configs(
                options=NodeConfigOptions(
                    moniker=f"bench-{i}",
                    proxy_app="unix://" + str(sockets / str(i)),
                    p2p_persistent_peers=peers,
                    block_policy_mode="periodic",
                    block_policy_interval="1s",
                    metrics=MetricsOptions(enabled=False),
                    simulation=SimulationOptions(enabled=simulation_enabled),
                    bds_enabled=False,
                    prometheus=False,
                )
            )
            comet = config["cometbft"]
            comet["rpc"]["laddr"] = f"tcp://127.0.0.1:{p2p + 1}"
            comet["p2p"].update(
                laddr=f"tcp://127.0.0.1:{p2p}", allow_duplicate_ip=True, addr_book_strict=False
            )
            comet["consensus"].update(
                timeout_commit="500ms", timeout_propose=f"{propose_timeout_ms}ms"
            )
            materialize_cometbft_home(
                home=home,
                config=comet,
                xian_config=config["xian"],
                genesis=genesis,
                priv_validator_key=validator["priv_validator_key"],
                node_key=node_keys[i],
            )
            for name, command in (
                ("app", [sys.executable, __file__, str(home)]),
                ("comet", [str(binary), "start", "--home", str(home)]),
            ):
                log = stack.enter_context((directory / f"node-{i}-{name}.log").open("wb"))
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
                stack.callback(stop_process, process)
                processes.append(process)
        yield processes


def identity(workspace, binary):
    import json
    import platform

    from release_manifest import cometbft_build_id, validate_cometbft_pins

    build = json.loads((workspace / "xian-stack/release-manifest.cometbft.json").read_text())[
        "build"
    ]
    validate_cometbft_pins(build)
    version = subprocess.check_output([binary, "version"], text=True).strip()
    if version.partition("+")[2] != cometbft_build_id(build):
        raise ValueError("binary must carry the pinned CometBFT build identity")
    import xian
    import xian_py
    from xian_compiler_core import compiler_version
    from xian_vm_core import runtime_info

    for module, repo in ((xian, "xian-abci"), (xian_py, "xian-py")):
        if not Path(module.__file__).resolve().is_relative_to((workspace / repo).resolve()):
            raise ValueError(f"run with the environment synced to {workspace / repo}")
    sources = {}
    for repo in ("xian-abci", "xian-contracting", "xian-configs", "xian-py", "xian-stack"):
        root = workspace / repo
        if not (root / ".git").exists():
            sources[repo] = (root / "revision.txt").read_text().strip()
        else:
            ref = subprocess.check_output(
                ["git", "-C", root, "rev-parse", "HEAD"], text=True
            ).strip()
            dirty = subprocess.check_output(["git", "-C", root, "status", "--porcelain"])
            sources[repo] = ref + ("-dirty" if dirty else "")
    with binary.open("rb") as stream:
        binary_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(
        comet_release=build["cometbft_version"],
        comet_version_output=version,
        binary_sha256=binary_hash,
        platform=platform.platform(),
        cpus=os.cpu_count(),
        python=platform.python_version(),
        revisions=sources,
        vm=runtime_info(),
        compiler=compiler_version(),
    )


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
