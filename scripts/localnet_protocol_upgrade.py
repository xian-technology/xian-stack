"""The opt-in `upgrade` suite: a governed protocol upgrade on a disposable chain.

Four validators run an application whose vm-core was built with the
`test-protocols` cargo feature; the fifth runs the release build. Governance
first schedules the test protocol and cancels it before the cutoff, then
schedules it again and refuses a cancel approved after the cutoff. The release
validator must stop with exit code 86 after committing the height before
activation and refuse to start again; the others cross the activation height,
where a transfer costs exactly one chi more (the test protocol's base chi).
Finally the stopped validator restarts on the test build and catches up.

The test build lives in its own virtual environment and uv cache, so its
vm-core wheel never reaches the shared cache that release environments use.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from localnet_chain_checks import (
    STACK,
    agreement,
    command,
    height,
    query,
    require,
    rpc,
    wait_height,
)
from localnet_common import GOVERNANCE_TX_CHI, E2EClient
from localnet_malachite_runtime import NativeRuntime
from malachite_localnet import FOUNDER_KEY, VALIDATOR_KEY, Localnet, reserve_ports
from release_protocols import check_runtime_info
from xian_py import Wallet

CHAIN_ID = "xian-upgrade-e2e"
RELEASE_NODE = 4
PROTOCOL_STOP_EXIT_CODE = 86
STOP_LOG = "protocol stop:"
# Blocks between sampling the head and the proposal executing, plus headroom
# for the votes, so the approval still meets the schedule's minimum lead.
ACTIVATION_MARGIN_BLOCKS = 12
VOTER_FUNDS = 10_000
PROBE_FUNDS = 100
PROBE = """
import json, xian_vm_core
info = xian_vm_core.runtime_info()
components = {p: xian_vm_core.protocol_components(p) for p in info["supported_protocols"]}
print(json.dumps({"info": info, "components": components}))
"""


# Build plumbing -----------------------------------------------------------


def test_protocol_builds(stack: Path, directory: Path, python: str, env: dict) -> list:
    """The two `uv sync` runs that create the test-protocol environment.

    The first installs the locked environment. The second rebuilds only
    vm-core with the feature: maturin applies MATURIN_PEP517_ARGS to every
    wheel it builds, and the other Rust wheels have no such feature. Command
    line features replace pyproject's `[tool.maturin] features` (maturin
    1.16), so the binding feature is repeated.
    """
    base = {
        **{name: value for name, value in env.items() if name != "MATURIN_PEP517_ARGS"},
        "UV_PROJECT_ENVIRONMENT": str(directory / "venv"),
        "UV_CACHE_DIR": str(directory / "uv-cache"),
    }
    sync = ["uv", "sync", "--frozen", "--no-dev", "--project", str(stack), "--python", python]
    return [
        (sync, base),
        (
            [*sync, "--reinstall-package", "xian-tech-vm-core"],
            {**base, "MATURIN_PEP517_ARGS": "--features python-extension,test-protocols"},
        ),
    ]


def test_protocol(info: dict) -> int:
    """The one test protocol a test-protocols build adds to the release table."""
    test = info.get("test_protocols") or []
    require(
        len(test) == 1 and test[0] in info.get("supported_protocols", []),
        f"not a test-protocols vm-core build: {info}",
    )
    return test[0]


async def run_build(argv: list, env: dict) -> None:
    result = await asyncio.to_thread(
        subprocess.run, argv, env=env, cwd=STACK, capture_output=True, text=True, timeout=3600
    )
    require(
        result.returncode == 0,
        f"test-protocol build failed ({result.returncode}): {result.stderr[-3000:]}",
    )


async def test_protocol_app(runner) -> Path:
    """The `xian-abci` of a test-protocols build: given, or built for this run."""
    given = runner.args.test_protocol_app_bin
    if given is not None:
        return Path(given).expanduser().resolve()
    require(runner.args.build, "the upgrade suite needs --test-protocol-app-bin or --build")
    directory = runner.output_dir / "test-protocols"
    for argv, env in test_protocol_builds(STACK, directory, sys.executable, dict(os.environ)):
        await run_build(argv, env)
    return directory / "venv/bin/xian-abci"


async def probe(app: Path) -> dict:
    """runtime_info and every supported protocol's components of an app's vm-core."""
    return json.loads(await command(app.with_name("python"), "-c", PROBE))


# Pure checks ----------------------------------------------------------------


def activation_height(head: int, governance_delay: int, min_lead: int) -> int:
    return head + max(governance_delay, min_lead) + ACTIVATION_MARGIN_BLOCKS


def schedule_entries(schedule: dict) -> list[tuple[int, int, int | None]]:
    return [
        (entry["from_height"], entry["protocol"], entry.get("proposal_id"))
        for entry in schedule["entries"]
    ]


def require_upcoming(status: dict, *, protocol: int, height: int, supported: bool, proposal: int):
    expected = {
        "from_height": height,
        "protocol": protocol,
        "supported": supported,
        "proposal_id": proposal,
    }
    require(status.get("next_upgrade") == expected, f"unexpected next upgrade: {status}")
    require(
        status.get("upgrade_required") is (not supported) and status.get("stop") is None,
        f"unexpected upgrade state: {status}",
    )


def require_running(status: dict, protocol: int):
    require(
        status.get("protocol") == protocol
        and status.get("supported") is True
        and status.get("next_upgrade") is None
        and status.get("stop") is None,
        f"expected protocol {protocol} without an upcoming upgrade: {status}",
    )


def require_protocol_info(info: dict | None, *, height: int, protocol: int, supported: bool):
    require(
        info is not None
        and info.get("next_upgrade_height") == str(height)
        and info.get("next_upgrade_protocol") == protocol
        and info.get("next_upgrade_supported") is supported
        and info.get("upgrade_required") is (not supported),
        f"unexpected /status protocol_info: {info}",
    )


def require_protocol_stop(returncode: int | None, logs: str, *, protocol: int, height: int):
    require(
        returncode == PROTOCOL_STOP_EXIT_CODE,
        f"expected exit code {PROTOCOL_STOP_EXIT_CODE}, got {returncode}",
    )
    stop = f"{STOP_LOG} the chain runs protocol {protocol} from height {height};"
    require(stop in logs, f"no '{stop}' log line")


def require_extra_base_chi(before: int, after: int):
    require(
        after == before + 1,
        f"a transfer used {before} chi before activation and {after} after; expected one more",
    )


# The live chain -------------------------------------------------------------


class UpgradeRuntime(NativeRuntime):
    """A native runtime whose validators may run different application builds."""

    def __init__(self, network, app_bins, node_bin, run_dir):
        super().__init__(network, app_bins[0], node_bin, run_dir)
        self.app_bins = dict(app_bins)

    def app_binary(self, node):
        return self.app_bins[node.index]


def node_logs(network: Localnet, node) -> str:
    home = network.node_home(node)
    return "".join(
        path.read_text(errors="replace") for path in sorted(home.rglob("*.log")) if path.is_file()
    )


async def wait_exit(process: subprocess.Popen, timeout: float) -> int | None:
    deadline = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < deadline:
        await asyncio.sleep(0.2)
    return process.poll()


class UpgradeChain:
    """Governance and observations on the disposable upgrade chain."""

    def __init__(self, runtime, session, founder, clients, components, protocol):
        self.runtime = runtime
        self.session = session
        self.founder = founder
        self.clients = clients
        self.components = components
        self.protocol = protocol
        self.network = runtime.network
        self.nodes = runtime.network.nodes
        self.release = self.nodes[RELEASE_NODE]
        self.upgraded = [node for node in self.nodes if node != self.release]
        self.cutoff = 0

    async def state(self, key: str, node=None):
        return await query(self.session, node or self.nodes[0], f"/get/{key}")

    async def head(self) -> int:
        return await height(self.session, self.nodes[0])

    async def wait_heights(self, nodes, target: int, timeout: float = 180):
        await asyncio.gather(
            *(wait_height(self.session, node, target, timeout=timeout) for node in nodes)
        )

    async def submit(self, client, contract, function, kwargs, *, chi=GOVERNANCE_TX_CHI):
        submission = await client.send_tx(contract, function, kwargs, chi=chi, wait_for_tx=True)
        require(
            submission.finalized and submission.receipt.success,
            f"{contract}.{function} failed: {submission.message}",
        )
        return submission

    async def propose(self, function: str, kwargs: dict) -> int:
        await self.submit(self.clients[0], "governance", function, kwargs)
        return int(await self.state("governance.proposal_count"))

    async def vote(self, proposal: int, voters):
        for client in voters:
            await self.submit(
                client, "governance", "vote", {"proposal_id": proposal, "support": True}
            )

    async def expect_status(self, proposal: int, expected: str):
        # Every upgraded validator commits the node-written status in one block.
        await self.wait_heights(self.upgraded, await self.head())
        key = f"governance.proposals:{proposal}:status"
        observed = [await self.state(key, node) for node in self.upgraded]
        require(
            observed == [expected] * len(observed),
            f"proposal {proposal} status {observed}, expected {expected}",
        )

    async def schedule(self) -> dict:
        return await query(self.session, self.nodes[0], "/execution_schedule")

    async def protocol_status(self, node) -> dict:
        return await query(self.session, node, "/protocol_status")

    async def release_protocol_info(self, target: int, timeout: float = 30) -> dict:
        # Malachite refreshes protocol_info at most once per committed block.
        deadline = time.monotonic() + timeout
        while True:
            info = (await rpc(self.session, self.release, "status")).get("protocol_info")
            if (info or {}).get("next_upgrade_height") == str(target):
                return info
            require(time.monotonic() < deadline, f"/status protocol_info stayed {info}")
            await asyncio.sleep(0.5)

    async def schedule_upgrade(self, delay: int, min_lead: int) -> tuple[int, int]:
        target = activation_height(await self.head(), delay, min_lead)
        proposal = await self.propose(
            "propose_protocol_upgrade",
            {
                "protocol": self.protocol,
                "components": self.components,
                "activation_height": target,
                "summary": "Localnet E2E test protocol",
                "uri": "local://localnet-e2e",
            },
        )
        await self.vote(proposal, self.clients[1:4])
        await self.expect_status(proposal, "scheduled")
        entries = schedule_entries(await self.schedule())
        require(
            entries[-1] == (target, self.protocol, proposal),
            f"the schedule lacks the governed entry: {entries}",
        )
        await self.wait_heights(self.nodes, await self.head() + 1)
        for node in self.nodes:
            require_upcoming(
                await self.protocol_status(node),
                protocol=self.protocol,
                height=target,
                supported=node != self.release,
                proposal=proposal,
            )
        info = await self.release_protocol_info(target)
        require_protocol_info(info, height=target, protocol=self.protocol, supported=False)
        return proposal, target

    async def cancel_before_cutoff(self, delay: int, min_lead: int) -> dict:
        upgrade, target = await self.schedule_upgrade(delay, min_lead)
        cancel = await self.propose("propose_protocol_cancel", {"protocol": self.protocol})
        await self.vote(cancel, self.clients[1:4])
        await self.expect_status(cancel, "applied")
        await self.expect_status(upgrade, "cancelled")
        entries = schedule_entries(await self.schedule())
        require(len(entries) == 1, f"the cancelled upgrade is still scheduled: {entries}")
        for node in self.nodes:
            status = await self.protocol_status(node)
            require(status.get("next_upgrade") is None, f"{node.name} still upgrades: {status}")
        return {"upgrade": upgrade, "cancel": cancel, "activation_height": target}

    async def probe_transfer(self, wallet: Wallet) -> int:
        """A fresh wallet's transfer with exactly its simulated chi: none is left unused."""
        async with E2EClient(
            self.nodes[0].rpc_url, CHAIN_ID, wallet, session=self.session
        ) as client:
            kwargs = {"amount": 1, "to": Wallet().public_key}
            estimated = (await client.estimate_chi("currency", "transfer", kwargs))["estimated"]
            submission = await self.submit(client, "currency", "transfer", kwargs, chi=estimated)
            require(
                submission.receipt.chi_used == estimated,
                f"transfer used {submission.receipt.chi_used} chi, simulated {estimated}",
            )
            return estimated

    async def cross(self, delay: int, min_lead: int, probes: list[Wallet]) -> dict:
        before = await self.probe_transfer(probes[0])
        upgrade, target = await self.schedule_upgrade(delay, min_lead)
        # Three yes votes keep the cancel open; the fourth lands after the cutoff.
        cancel = await self.propose("propose_protocol_cancel", {"protocol": self.protocol})
        await self.vote(cancel, self.clients[1:3])
        await self.wait_heights(self.upgraded, target - self.cutoff)
        await self.vote(cancel, self.clients[3:4])
        await self.expect_status(cancel, "refused")
        await self.expect_status(upgrade, "scheduled")
        stopped = await self.release_stops(target)
        await self.wait_heights(self.upgraded, target + 2)
        for node in self.upgraded:
            require_running(await self.protocol_status(node), self.protocol)
        after = await self.probe_transfer(probes[1])
        require_extra_base_chi(before, after)
        return {
            "upgrade": upgrade,
            "late_cancel": cancel,
            "activation_height": target,
            "release_node": stopped,
            "transfer_chi": {"before": before, "after": after},
            "consensus": await agreement(self.session, self.upgraded, window=3),
        }

    async def release_stops(self, target: int) -> dict:
        process = self.runtime.apps[self.release]
        last = None
        deadline = time.monotonic() + 240
        while process.poll() is None and time.monotonic() < deadline:
            with contextlib.suppress(Exception):
                last = await height(self.session, self.release)
            await asyncio.sleep(0.2)
        stop = {"protocol": self.protocol, "height": target}
        require_protocol_stop(process.poll(), node_logs(self.network, self.release), **stop)
        require(last is None or last <= target - 1, f"the release node passed {target - 1}")
        await self.runtime.stop_node(self.release)
        # Startup refuses before the application opens its socket.
        logged = node_logs(self.network, self.release).count(STOP_LOG)
        self.runtime.start_app(self.release)
        restarted = self.runtime.apps.pop(self.release)
        returncode = await wait_exit(restarted, 60)
        if returncode is None:
            restarted.kill()
            restarted.wait()
        logs = node_logs(self.network, self.release)
        require_protocol_stop(returncode, logs, **stop)
        require(logs.count(STOP_LOG) > logged, "the refused restart logged no protocol stop")
        require(
            not self.runtime.abci_socket(self.release).exists(),
            "the refused application opened its socket",
        )
        return {
            "last_seen_height": last,
            "exit_code": process.poll(),
            "restart_exit_code": returncode,
        }

    async def catch_up(self, target: int) -> dict:
        self.runtime.app_bins[RELEASE_NODE] = self.runtime.app_bins[0]
        await self.runtime.start_nodes([self.release])
        head = await self.head()
        require(head > target, "catch-up does not cross the activation height")
        await wait_height(self.session, self.release, head, timeout=180)
        require_running(await self.protocol_status(self.release), self.protocol)
        return {
            "caught_up_to": head,
            "consensus": await agreement(self.session, self.nodes, window=3),
        }

    async def run(self) -> dict:
        schedule = await self.schedule()
        min_lead = int(schedule["min_lead_blocks"])
        self.cutoff = int(schedule["cancel_cutoff_blocks"])
        delay = int(await self.state("governance.metadata:min_upgrade_delay_blocks"))
        floor = await self.state("governance.metadata:upgrade_lead_floor_blocks")
        require(floor == min_lead, f"governance lead floor {floor} differs from {min_lead}")
        probes = [Wallet(), Wallet()]
        await fund(self.session, self.network, self.founder, probes, PROBE_FUNDS)
        cancelled = await self.cancel_before_cutoff(delay, min_lead)
        crossed = await self.cross(delay, min_lead, probes)
        return {
            "protocol": self.protocol,
            "min_lead_blocks": min_lead,
            "cancel_cutoff_blocks": self.cutoff,
            "min_upgrade_delay_blocks": delay,
            "cancel_before_cutoff": cancelled,
            "upgrade": crossed,
            "catch_up": await self.catch_up(crossed["activation_height"]),
        }


async def fund(session, network, founder: Wallet, wallets, amount):
    async with E2EClient(network.nodes[0].rpc_url, CHAIN_ID, founder, session=session) as client:
        for wallet in wallets:
            submission = await client.send_tx(
                "currency",
                "transfer",
                {"amount": amount, "to": wallet.public_key},
                wait_for_tx=True,
            )
            require(
                submission.finalized and submission.receipt.success,
                f"funding failed: {submission.message}",
            )


async def protocol_upgrade(runner, session, offset: int) -> dict:
    release_app = runner.native.app_bin
    test_app = await test_protocol_app(runner)
    release, test = await probe(release_app), await probe(test_app)
    check_runtime_info(release["info"])
    protocol = test_protocol(test["info"])
    home = runner.output_dir / "upgrade-malachite"
    await command(
        sys.executable,
        STACK / "scripts/backend.py",
        "malachite-localnet-init",
        "--home",
        home,
        "--nodes",
        len(runner.nodes),
        "--port-offset",
        offset,
        "--chain-id",
        CHAIN_ID,
        timeout=240,
    )
    network = Localnet.load(home)
    founder = Wallet((home / FOUNDER_KEY).read_text().strip())
    voters = [
        Wallet((network.node_home(node) / VALIDATOR_KEY).read_text().strip())
        for node in network.nodes[:4]
    ]
    app_bins = {node.index: test_app for node in network.nodes}
    app_bins[RELEASE_NODE] = release_app
    with tempfile.TemporaryDirectory(prefix="xian-upg-", dir="/tmp") as sockets:
        runtime = UpgradeRuntime(network, app_bins, runner.native.node_bin, Path(sockets))
        try:
            with reserve_ports(network):
                await runtime.links.start(network)
            await runtime.start_nodes(network.nodes)
            await fund(session, network, founder, voters, VOTER_FUNDS)
            async with contextlib.AsyncExitStack() as stack:
                clients = [
                    await stack.enter_async_context(
                        E2EClient(network.nodes[0].rpc_url, CHAIN_ID, wallet, session=session)
                    )
                    for wallet in voters
                ]
                components = test["components"][str(protocol)]
                chain = UpgradeChain(runtime, session, founder, clients, components, protocol)
                result = await chain.run()
            return {"release_app": str(release_app), "test_app": str(test_app), **result}
        finally:
            await runtime.close()
