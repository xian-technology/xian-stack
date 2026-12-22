import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import localnet_protocol_upgrade as upgrade
from localnet_e2e_phases import SUITES, phase_names, validate_suite
from localnet_e2e_support import E2EError
from malachite_localnet import Localnet, Node

RELEASE_INFO = {"supported_protocols": [1], "test_protocols": []}
TEST_INFO = {"supported_protocols": [1, 2], "test_protocols": [2]}


def test_the_upgrade_runs_in_full_and_its_own_suite():
    suites = [name for name in SUITES if "28-protocol-upgrade" in phase_names(name)]
    assert suites == ["full", "upgrade"]
    assert phase_names("upgrade") == [
        "00-bootstrap",
        "01-health",
        "02-abci-consistency",
        "28-protocol-upgrade",
    ]


def test_the_runner_accepts_a_prebuilt_test_protocol_application():
    from test_localnet_block_ordering_phase import localnet_e2e as e2e

    args = e2e.build_parser().parse_args(["--suite", "upgrade"])
    assert args.test_protocol_app_bin is None
    args = e2e.build_parser().parse_args(["--test-protocol-app-bin", "/opt/test/xian-abci"])
    assert args.test_protocol_app_bin == Path("/opt/test/xian-abci")


@pytest.mark.parametrize("suite", ["full", "upgrade"])
def test_a_run_without_a_test_build_fails_before_bootstrap(tmp_path, monkeypatch, suite):
    from test_localnet_block_ordering_phase import localnet_e2e as e2e

    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    runner = e2e.E2ERunner(e2e.build_parser().parse_args(["--suite", suite, "--no-build"]))
    runner.bootstrap = AsyncMock()
    with pytest.raises(E2EError, match="--test-protocol-app-bin or --build"):
        asyncio.run(runner.run())
    runner.bootstrap.assert_not_awaited()


@pytest.mark.parametrize(
    ("suite", "test_build"), [("full", True), ("upgrade", True), ("core", False), ("load", False)]
)
def test_only_suites_with_the_upgrade_need_a_test_build(suite, test_build):
    validate_suite(suite, intentkit_enabled=False, test_build=test_build)


def test_the_test_build_rebuilds_only_vm_core_with_the_feature_in_its_own_cache(tmp_path):
    env = {"PATH": "/bin", "MATURIN_PEP517_ARGS": "--release"}
    (install, install_env), (rebuild, rebuild_env) = upgrade.test_protocol_builds(
        Path("/stack"), tmp_path, "/usr/bin/python3", env
    )
    sync = ["uv", "sync", "--frozen", "--no-dev", "--project", "/stack", "--python"]
    assert install == [*sync, "/usr/bin/python3"]
    assert rebuild == [*install, "--reinstall-package", "xian-tech-vm-core"]
    for built in (install_env, rebuild_env):
        assert built["UV_PROJECT_ENVIRONMENT"] == str(tmp_path / "venv")
        assert built["UV_CACHE_DIR"] == str(tmp_path / "uv-cache")
        assert built["PATH"] == "/bin"
    assert "MATURIN_PEP517_ARGS" not in install_env
    assert rebuild_env["MATURIN_PEP517_ARGS"] == "--features python-extension,test-protocols"


def test_the_test_protocol_comes_from_the_build():
    assert upgrade.test_protocol(TEST_INFO) == 2
    for info in (RELEASE_INFO, {"supported_protocols": [1], "test_protocols": [2]}):
        with pytest.raises(E2EError, match="not a test-protocols"):
            upgrade.test_protocol(info)


def runner(tmp_path, *, given=None):
    args = SimpleNamespace(test_protocol_app_bin=given)
    return SimpleNamespace(args=args, output_dir=tmp_path)


def test_a_given_test_application_is_used_as_is(tmp_path, monkeypatch):
    monkeypatch.setattr(upgrade, "run_build", pytest.fail)
    app = asyncio.run(upgrade.test_protocol_app(runner(tmp_path, given=tmp_path / "bin/app")))
    assert app == tmp_path / "bin/app"


def test_without_a_given_application_the_suite_builds_one(tmp_path, monkeypatch):
    builds = []

    async def run_build(argv, env):
        builds.append(argv)

    monkeypatch.setattr(upgrade, "run_build", run_build)
    app = asyncio.run(upgrade.test_protocol_app(runner(tmp_path)))
    assert app == tmp_path / "test-protocols/venv/bin/xian-abci"
    assert len(builds) == 2


def test_a_failed_build_step_reports_its_status_and_output():
    env = {"PATH": "/usr/bin:/bin", "STEP": "test"}
    script = 'import os, sys; print(os.environ["STEP"], file=sys.stderr); sys.exit({})'
    asyncio.run(upgrade.run_build([sys.executable, "-c", script.format(0)], env))
    with pytest.raises(E2EError, match=r"test-protocol build failed \(3\): test\n$"):
        asyncio.run(upgrade.run_build([sys.executable, "-c", script.format(3)], env))


def test_activation_leaves_the_governance_delay_and_a_margin():
    assert upgrade.activation_height(100, 40, 20) == 100 + 40 + upgrade.ACTIVATION_MARGIN_BLOCKS
    assert upgrade.activation_height(100, 10, 20) == 100 + 20 + upgrade.ACTIVATION_MARGIN_BLOCKS


def status(**fields):
    base = {
        "committed_height": 98,
        "next_height": 99,
        "protocol": 1,
        "supported": True,
        "next_upgrade": {"from_height": 120, "protocol": 2, "supported": False, "proposal_id": 7},
        "upgrade_required": True,
        "stop": None,
        "supported_protocols": [1],
    }
    return {**base, **fields}


def test_an_upcoming_upgrade_is_reported_per_build():
    expected = {"protocol": 2, "height": 120, "proposal": 7}
    upgrade.require_upcoming(status(), supported=False, **expected)
    ready = status(
        next_upgrade={"from_height": 120, "protocol": 2, "supported": True, "proposal_id": 7},
        upgrade_required=False,
    )
    upgrade.require_upcoming(ready, supported=True, **expected)
    for wrong in (
        status(upgrade_required=False),
        status(stop="the chain runs protocol 2 from height 120"),
        status(next_upgrade=None),
    ):
        with pytest.raises(E2EError):
            upgrade.require_upcoming(wrong, supported=False, **expected)
    with pytest.raises(E2EError):
        upgrade.require_upcoming(status(), supported=True, **expected)


def test_after_activation_the_new_protocol_runs():
    upgrade.require_running(status(protocol=2, next_upgrade=None), 2)
    with pytest.raises(E2EError):
        upgrade.require_running(status(protocol=2), 2)
    with pytest.raises(E2EError):
        upgrade.require_running(status(protocol=1, next_upgrade=None), 2)


def test_the_node_status_reports_the_upgrade_with_string_heights():
    info = {
        "protocol": 1,
        "supported_protocols": [1],
        "next_upgrade_height": "120",
        "next_upgrade_protocol": 2,
        "next_upgrade_supported": False,
        "upgrade_required": True,
    }
    upgrade.require_protocol_info(info, height=120, protocol=2, supported=False)
    for wrong in (None, {**info, "next_upgrade_height": 120}, {**info, "upgrade_required": False}):
        with pytest.raises(E2EError):
            upgrade.require_protocol_info(wrong, height=120, protocol=2, supported=False)


def test_a_protocol_stop_needs_the_exit_code_and_the_message():
    logs = (
        "ERROR protocol stop: the chain runs protocol 2 from height 120; this build supports "
        "protocols 1; install a release that supports protocol 2\n"
    )
    upgrade.require_protocol_stop(86, logs, protocol=2, height=120)
    for code, text in ((1, logs), (None, logs), (86, "protocol stop: other"), (86, "")):
        with pytest.raises(E2EError):
            upgrade.require_protocol_stop(code, text, protocol=2, height=120)


def test_the_test_protocol_charges_exactly_one_more_chi():
    upgrade.require_extra_base_chi(140, 141)
    for after in (140, 142):
        with pytest.raises(E2EError, match="expected one more"):
            upgrade.require_extra_base_chi(140, after)


def test_schedule_entries_keep_the_proposal():
    schedule = {
        "entries": [
            {"from_height": 1, "protocol": 1, "components": {}},
            {"from_height": 120, "protocol": 2, "components": {}, "proposal_id": 7},
        ]
    }
    assert upgrade.schedule_entries(schedule) == [(1, 1, None), (120, 2, 7)]


def test_each_validator_starts_its_own_application_build(tmp_path, monkeypatch):
    nodes = tuple(Node(index, 1000 + index, 2000 + index, 3000 + index, "p") for index in range(2))
    network = Localnet(tmp_path, "chain", nodes)
    runtime = upgrade.UpgradeRuntime(
        network, {0: Path("/test/xian-abci"), 1: Path("/release/xian-abci")}, Path("/n"), tmp_path
    )
    commands = {}
    monkeypatch.setattr(
        runtime, "spawn", lambda node, role, cmd: commands.setdefault(node.index, cmd)
    )
    for node in nodes:
        runtime.start_app(node)
    assert commands[0][0] == Path("/test/xian-abci")
    assert commands[1][0] == Path("/release/xian-abci")


def test_logs_are_read_from_the_whole_node_home(tmp_path):
    node = Node(0, 1, 2, 3, "p")
    network = Localnet(tmp_path, "chain", (node,))
    home = network.node_home(node)
    (home / "app/xian/logs").mkdir(parents=True)
    (home / "app.log").write_text("first\n")
    (home / "app/xian/logs/engine.log").write_text("protocol stop: x\n")
    assert "protocol stop: x" in upgrade.node_logs(network, node)


def stop_chain(tmp_path, app_code):
    app = tmp_path / "xian-abci"
    app.write_text(f"#!{sys.executable}\n{app_code}")
    app.chmod(0o700)
    nodes = tuple(Node(index, 1, 2, 3, "p") for index in range(5))
    network = Localnet(tmp_path, "chain", nodes)
    for node in nodes:
        network.node_home(node).mkdir(parents=True)
    runtime = upgrade.UpgradeRuntime(
        network, {node.index: app for node in nodes}, tmp_path / "node", tmp_path
    )
    chain = upgrade.UpgradeChain(runtime, None, None, [], {}, 2)

    async def unreachable(_session, _node):
        raise OSError("down")

    return chain, unreachable


STOPPING_APP = """
import sys
print("ERROR protocol stop: the chain runs protocol 2 from height 120; this build supports "
      "protocols 1; install a release that supports protocol 2", file=sys.stderr)
sys.exit(86)
"""


def test_the_release_node_stops_and_refuses_to_restart(tmp_path, monkeypatch):
    chain, unreachable = stop_chain(tmp_path, STOPPING_APP)
    monkeypatch.setattr(upgrade, "height", unreachable)
    chain.runtime.start_app(chain.release)
    result = asyncio.run(chain.release_stops(120))
    assert result == {"last_seen_height": None, "exit_code": 86, "restart_exit_code": 86}
    assert chain.release not in chain.runtime.apps


@pytest.mark.parametrize(("seen", "passed"), [(119, False), (120, True)])
def test_the_release_node_must_stop_before_the_activation_height(
    tmp_path, monkeypatch, seen, passed
):
    chain, _ = stop_chain(tmp_path, "import time\ntime.sleep(0.6)\n" + STOPPING_APP)

    async def head(_session, node):
        assert node == chain.release
        return seen

    monkeypatch.setattr(upgrade, "height", head)
    chain.runtime.start_app(chain.release)
    if passed:
        with pytest.raises(E2EError, match="the release node passed 119"):
            asyncio.run(chain.release_stops(120))
    else:
        assert asyncio.run(chain.release_stops(120))["last_seen_height"] == 119


@pytest.mark.parametrize(
    "restart",
    [
        "import sys\nsys.exit(1)",
        "import sys\nsys.exit(86)",
    ],
)
def test_a_restart_must_refuse_with_the_stop_message(tmp_path, monkeypatch, restart):
    chain, unreachable = stop_chain(tmp_path, STOPPING_APP)
    monkeypatch.setattr(upgrade, "height", unreachable)
    chain.runtime.start_app(chain.release)
    chain.runtime.apps[chain.release].wait()
    app = chain.runtime.app_bins[upgrade.RELEASE_NODE]
    app.write_text(f"#!{sys.executable}\n{restart}")
    with pytest.raises(E2EError):
        asyncio.run(chain.release_stops(120))


def test_the_release_node_status_is_polled_until_it_shows_the_upgrade(tmp_path, monkeypatch):
    chain, _ = stop_chain(tmp_path, "")
    replies = [{}, {"protocol_info": None}, {"protocol_info": {"next_upgrade_height": "120"}}]

    async def status(_session, node, method):
        assert (node, method) == (chain.release, "status")
        return replies.pop(0) if len(replies) > 1 else replies[0]

    monkeypatch.setattr(upgrade, "rpc", status)
    pause = asyncio.sleep
    monkeypatch.setattr(upgrade.asyncio, "sleep", lambda _delay: pause(0.01))
    assert asyncio.run(chain.release_protocol_info(120)) == {"next_upgrade_height": "120"}
    replies[:] = [{"protocol_info": {"next_upgrade_height": None}}]
    with pytest.raises(E2EError, match="protocol_info stayed"):
        asyncio.run(chain.release_protocol_info(120, timeout=0.05))
