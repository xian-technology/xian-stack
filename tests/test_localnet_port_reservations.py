"""Dynamic E2E services must leave the native listeners free for startup."""

import asyncio
import runpy
import socket
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_malachite_localnet import free_port_offset

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import localnet_malachite_e2e as e2e
from malachite_localnet import LOOPBACK, Localnet, Node


def can_listen(port):
    try:
        with socket.create_server((LOOPBACK, port)):
            return True
    except OSError:
        return False


def full_suite(root, offset):
    runner = e2e.MalachiteE2EMixin()
    runner.args = SimpleNamespace(
        build=False,
        malachite_node_bin=None,
        malachite_app_bin=None,
        malachite_native_app_bin=None,
        port_offset=offset,
        bds_node_index=0,
        log_level="INFO",
        suite="full",
        intentkit_x402=False,
    )
    runner.output_dir = runner.socket_home = root
    return runner


def graphql_rehearsal(root, offset):
    script = runpy.run_path(str(Path(e2e.__file__).with_name("rehearse-graphql.py")))
    args = script["arguments"](["--image", "unused", "--port-offset", str(offset)])
    return script["Rehearsal"](root, args)


@pytest.mark.parametrize("suite, held_ports", [(full_suite, 33), (graphql_rehearsal, 15)])
def test_bootstrap_protects_native_ports_during_dynamic_allocation(
    tmp_path, monkeypatch, suite, held_ports
):
    offset = free_port_offset(11)
    first = 37000 + offset
    nodes = tuple(
        Node(i, p, p + 1, p + 2, str(i)) for i, p in enumerate(range(first, first + 15, 3))
    )
    network = Localnet(tmp_path, "test", nodes)
    runner = suite(tmp_path, offset)
    monkeypatch.setattr("malachite_localnet_init.initialize", lambda *args, **kwargs: None)
    monkeypatch.setattr(e2e, "find_binary", lambda *_: None)
    monkeypatch.setattr(e2e.Localnet, "load", lambda home: network)
    monkeypatch.setattr(e2e, "configure_apps", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        runner, "use_native_network", lambda network: setattr(runner, "nodes", nodes)
    )
    ports = range(first, first + held_ports)
    observations = []

    async def allocate(*args):
        observations.append([port for port in ports if can_listen(port)])

    async def launch(runtime, validators):
        assert all(can_listen(port) for port in ports)

    monkeypatch.setattr(e2e.NativePostgres, "start", allocate)
    monkeypatch.setattr("localnet_malachite_runtime.PeerLinks.start", allocate)
    monkeypatch.setattr(e2e.NativeRuntime, "start_nodes", launch)
    asyncio.run(runner.bootstrap(None))
    assert observations == [[], []]


def test_shutdown_releases_partial_reservations(tmp_path):
    from malachite_localnet import reserve_ports

    first = 37000 + free_port_offset(1)
    network = Localnet(tmp_path, "test", (Node(0, first, first + 1, first + 2, "peer"),))
    with socket.create_server((LOOPBACK, first + 2)):
        with pytest.raises(ValueError, match=str(first + 2)), reserve_ports(network):
            pytest.fail("overlapping network started")
        assert can_listen(first) and can_listen(first + 1)


@pytest.mark.parametrize(
    "first, auxiliary", [(38000, 38018), (65503, 65521), (65504, 65489), (65518, 65503)]
)
def test_reservations_match_auxiliary_and_observer_addresses(first, auxiliary):
    runner = e2e.MalachiteE2EMixin()
    runner.args = SimpleNamespace(suite="core", port_offset=first - 37000)
    nodes = tuple(
        Node(i, p, p + 1, p + 2, str(i)) for i, p in enumerate(range(first, first + 15, 3))
    )
    runner.native = SimpleNamespace(network=Localnet(Path("."), "test", nodes))
    assert 37000 + runner.auxiliary_port_offset() == auxiliary
    assert set(runner.extra_ports()) == set(range(first + 15, first + 18)) | set(
        range(auxiliary, auxiliary + 15)
    )
    runner.args.suite = "load"
    assert not runner.extra_ports()


def test_health_reports_an_exited_validator_without_waiting_for_rpc(tmp_path):
    runner = e2e.MalachiteE2EMixin()
    runner.args = SimpleNamespace(rpc_timeout_seconds=0.1)
    node = Node(3, 38009, 38010, 38011, "peer")
    runner.nodes = [node]
    runner.native = e2e.NativeRuntime(Localnet(tmp_path, "test", (node,)), None, None, tmp_path)
    runner.native.nodes[node] = SimpleNamespace(poll=lambda: 1)
    with pytest.raises(RuntimeError, match="node-3 consensus exited with status 1"):
        asyncio.run(runner.health_phase(None))


def test_rejects_an_observer_triplet_that_overflows_tcp_ports(tmp_path):
    node = Node(4, 65531, 65532, 65533, "peer")
    with pytest.raises(ValueError, match="replica"):
        Localnet(tmp_path, "test", (node,)).observer_ports()


def test_init_counts_all_three_validator_ports_at_the_boundaries():
    from malachite_localnet_init import BASE_PORT, rpc_ports

    for first in (1024, 65533):
        assert list(rpc_ports(1, first - BASE_PORT)) == [first]
    for first in (1023, 65534):
        with pytest.raises(ValueError, match="validator ports"):
            rpc_ports(1, first - BASE_PORT)


@pytest.mark.parametrize("override", [None, "0", "1000", "-12000"])
def test_make_and_direct_e2e_share_restart_safe_defaults(override, monkeypatch):
    import shlex
    import subprocess

    from malachite_localnet_init import rpc_ports
    from test_localnet_block_ordering_phase import localnet_e2e

    monkeypatch.delenv("LOCALNET_E2E_PORT_OFFSET", raising=False)
    args = ["make", "-n", "localnet-e2e"]
    if override is not None:
        args.append(f"LOCALNET_E2E_PORT_OFFSET={override}")
    recipe = subprocess.check_output(args, cwd=Path(__file__).parents[1], text=True)
    argv = shlex.split(recipe.split("./scripts/localnet-e2e.py", 1)[1].replace("\\\n", " "))
    parser = localnet_e2e.build_parser()
    offset = parser.parse_args(argv).port_offset
    if override is not None:
        assert offset == int(override)
        return
    assert offset == parser.parse_args([]).port_offset
    first = rpc_ports(5, offset).start
    # Outbound connections can claim a stopped validator's port and keep it
    # in TIME_WAIT. All 33 listeners must sit below Linux's dynamic range.
    assert 1024 <= first and first + 32 < 32768


def test_the_other_release_networks_stay_below_the_dynamic_range_too(tmp_path):
    from malachite_localnet_init import rpc_ports
    from test_localnet_block_ordering_phase import localnet_e2e
    from validator_network import ValidatorNetwork

    script = runpy.run_path(str(Path(e2e.__file__).with_name("rehearse-graphql.py")))
    offsets = (
        localnet_e2e.build_parser().parse_args([]).port_offset,
        script["arguments"](["--image", "unused"]).port_offset,
        ValidatorNetwork(tmp_path).port_offset,
    )
    starts = [rpc_ports(5, offset).start for offset in offsets]
    # Each block holds 33 listeners at most, and no two suites share a port.
    assert all(right - left >= 33 for left, right in zip(starts, starts[1:], strict=False))
    assert starts[-1] + 33 <= 32768


@pytest.mark.parametrize(
    "crate, name", [("malachite-node", "xian-malachite"), ("native-app", "xian-replay")]
)
def test_rust_binaries_are_built_only_when_none_is_given(tmp_path, monkeypatch, crate, name):
    runner = e2e.MalachiteE2EMixin()
    runner.args = SimpleNamespace(build=True)
    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path))
    built = tmp_path / "release" / name
    builds = []

    async def cargo(*args, **_):
        builds.append(args)
        built.parent.mkdir()
        built.write_text("")
        built.chmod(0o755)

    monkeypatch.setattr(e2e, "command", cargo)
    assert asyncio.run(runner.rust_binary(crate, None)) == built
    [build] = builds
    assert build[:2] == ("cargo", "build") and "--release" in build
    assert build[-1].parts[-2:] == (crate, "Cargo.toml") and build[-1].is_file()

    assert asyncio.run(runner.rust_binary(crate, built)) == built
    runner.args.build = False
    assert asyncio.run(runner.rust_binary(crate, None)) == built
    assert len(builds) == 1
