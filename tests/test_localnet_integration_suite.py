import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))
from localnet_e2e_phases import bind_phase_sequence, phase_names
from test_localnet_block_ordering_phase import localnet_e2e as e2e

EXPECTED = [
    "00-bootstrap",
    "01-health",
    "02-abci-consistency",
    "03-x402-exact",
    "03-intentkit-x402",
]


def test_integration_suite_runs_only_prerequisites_and_payment_checks():
    runner = SimpleNamespace(
        bootstrap=AsyncMock(return_value={}),
        health_phase=AsyncMock(return_value={}),
        abci_consistency_phase=AsyncMock(return_value={}),
        x402_exact_phase=AsyncMock(return_value={}),
        intentkit_x402_phase=AsyncMock(return_value={}),
    )
    session = object()
    sequence = bind_phase_sequence(runner, session, suite="intentkit-x402")
    assert [name for name, _ in sequence] == EXPECTED
    for _, operation in sequence:
        asyncio.run(operation())
    for method in vars(runner).values():
        method.assert_awaited_once_with(session)
    assert len(phase_names()) == 36


@pytest.mark.parametrize("suite", ["unknown", ""])
def test_unknown_suite_cannot_succeed_without_checks(suite):
    with pytest.raises(ValueError, match="suite"):
        phase_names(suite)


@pytest.mark.parametrize("flag", ["--engine", "--resume-dir", "--start-phase"])
def test_native_parser_rejects_reuse_or_engine_selection(flag):
    parser = e2e.build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([flag, "malachite"])


def test_native_runs_started_in_the_same_second_get_separate_private_homes(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    started_at = e2e.datetime(2026, 12, 11, tzinfo=e2e.UTC)
    monkeypatch.setattr(e2e, "datetime", SimpleNamespace(now=lambda zone: started_at))
    first = e2e.E2ERunner(e2e.build_parser().parse_args([]))
    second = e2e.E2ERunner(e2e.build_parser().parse_args([]))

    assert first.output_dir != second.output_dir
    assert first.output_dir.is_dir() and second.output_dir.is_dir()
    assert first.output_dir.stat().st_mode & 0o077 == 0
    assert second.output_dir.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("enabled", [False, True])
def test_malachite_full_inventory_reports_every_required_phase(tmp_path, monkeypatch, enabled):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    args = e2e.build_parser().parse_args(["--suite", "full"])
    args.intentkit_x402 = enabled
    runner = e2e.E2ERunner(args)
    coverage = asyncio.run(runner.finalize_summary())["phase_inventory"]
    assert list(coverage) == phase_names("full")
    optional = [name for name, item in coverage.items() if not item["required"]]
    assert optional == ([] if enabled else ["03-intentkit-x402"])
    assert [name for name, _ in bind_phase_sequence(runner, object())] == list(coverage)


@pytest.mark.parametrize("failure", ["stabilization", "cleanup"])
def test_native_summary_marks_failures_outside_a_phase(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    runner = e2e.E2ERunner(e2e.build_parser().parse_args([]))

    async def fail_outside_phase(self):
        if failure == "stabilization":
            raise e2e.E2EError(failure)
        (self.output_dir / "summary.json").write_text(json.dumps({"ok": True}))
        self.native = SimpleNamespace(close=AsyncMock(side_effect=e2e.E2EError(failure)))
        return 0

    monkeypatch.setattr(e2e.ApplicationChecks, "run", fail_outside_phase)
    with pytest.raises(e2e.E2EError, match=failure):
        asyncio.run(runner.run())
    summary = json.loads((runner.output_dir / "summary.json").read_text())
    assert summary["ok"] is False
    assert summary["engine"] == "malachite"


def test_focused_suite_rejects_disabled_intentkit_before_bootstrap(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    args = e2e.build_parser().parse_args(["--suite", "intentkit-x402"])
    runner = e2e.E2ERunner(args)
    runner.bootstrap = AsyncMock()
    with pytest.raises(e2e.E2EError, match="requires --intentkit-x402"):
        asyncio.run(runner.run())
    runner.bootstrap.assert_not_awaited()


def test_required_integration_phase_cannot_be_reported_as_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    args = e2e.build_parser().parse_args(["--suite", "intentkit-x402", "--intentkit-x402"])
    runner = e2e.E2ERunner(args)
    monkeypatch.setattr(e2e, "collect_failure_diagnostics", AsyncMock(return_value={}))
    with pytest.raises(e2e.E2EError, match="required.*skipped"):
        asyncio.run(
            runner.run_phase("03-intentkit-x402", AsyncMock(return_value={"skipped": True}))
        )
    assert runner.phase_results[-1].ok is False


def test_focused_runner_executes_required_checks_and_records_suite(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    runner = e2e.E2ERunner(
        e2e.build_parser().parse_args(["--suite", "intentkit-x402", "--intentkit-x402"])
    )
    for method in [
        "bootstrap",
        "health_phase",
        "abci_consistency_phase",
        "x402_exact_phase",
        "intentkit_x402_phase",
    ]:
        setattr(runner, method, AsyncMock(return_value={"checked": True}))
    assert asyncio.run(runner.run()) == 0
    assert [phase.name for phase in runner.phase_results] == EXPECTED
    assert asyncio.run(runner.finalize_summary())["suite"] == "intentkit-x402"


def test_full_suite_retains_optional_skip_behavior(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    runner = e2e.E2ERunner(e2e.build_parser().parse_args(["--suite", "full"]))
    details = asyncio.run(
        runner.run_phase("03-intentkit-x402", AsyncMock(return_value={"skipped": True}))
    )
    assert details["skipped"] is True
    assert runner.phase_results[-1].ok is True


@pytest.mark.parametrize("finalized", [True, False])
def test_conflict_phase_isolates_the_deliberate_revert_signer(finalized):
    funded = set()
    race_senders = set()

    async def fund_wallets(_session, wallets, *, amount):
        assert amount == 5_000
        funded.update(wallet.public_key for wallet in wallets)

    @asynccontextmanager
    async def client(wallet, node_index, _session):
        async def submit(_contract, _function, kwargs, *, wait_for_tx):
            assert wallet.public_key in funded
            if wait_for_tx:
                assert wallet.public_key not in race_senders
                assert node_index == 2
                assert kwargs == {"slot": "", "amount": -1}
                return e2e.TransactionSubmission.from_dict(
                    {
                        "submitted": True,
                        "admission": "unknown" if finalized else "rejected",
                        "finalized": finalized,
                        "message": "slot is required.",
                        "receipt": {"success": False, "message": "slot is required."}
                        if finalized
                        else None,
                    }
                )
            race_senders.add(wallet.public_key)
            return e2e.TransactionSubmission.from_dict(
                {"submitted": True, "admission": "unknown", "tx_hash": f"claim-{node_index}"}
            )

        yield SimpleNamespace(
            send_tx=submit,
            wait_for_tx=AsyncMock(
                return_value=SimpleNamespace(success=node_index == 0, execution={}, message=None)
            ),
            call=AsyncMock(return_value=1),
        )

    runner = SimpleNamespace(
        contracts={"conflict": "con_conflict"},
        seed="conflict-test",
        run_id="conflict-test",
        fund_wallets=fund_wallets,
        client=client,
    )
    if not finalized:
        with pytest.raises(e2e.E2EError, match="expected a finalized failure receipt"):
            asyncio.run(e2e.E2ERunner.conflict_phase(runner, object()))
        return
    result = asyncio.run(e2e.E2ERunner.conflict_phase(runner, object()))
    assert len(race_senders) == 2
    assert result["invalid_result"]["finalized"] is True
    assert result["invalid_result"]["success"] is False


def test_disposable_apps_enable_one_indexer_and_support_trace_rehearsal(tmp_path):
    import tomllib

    from localnet_malachite_runtime import configure_apps

    nodes = [
        SimpleNamespace(index=i, rpc_url=f"http://127.0.0.1:{37000 + 3 * i}") for i in range(2)
    ]
    network = SimpleNamespace(nodes=nodes, node_home=lambda node: tmp_path / str(node.index))
    db = SimpleNamespace(port=45123, password_file=tmp_path / "bds-secret")
    configure_apps(network, database=db, bds_index=1, log_level="INFO")
    paths = [network.node_home(node) / "app/config/xian.toml" for node in nodes]
    for path in paths:
        initial = tomllib.loads(path.read_text())
        assert not initial["app_log_json"] and not initial["transaction_trace_logging"]
        assert path.stat().st_mode & 0o077 == 0
    e2e.update_logging_config(
        level="TRACE", trace_logging=True, json_logging=True, config_paths=paths
    )
    for node, path in zip(nodes, paths, strict=True):
        settings = tomllib.loads(path.read_text())
        assert settings["metrics_enabled"] is False
        assert settings["bds_enabled"] is (node.index == 1)
        assert settings["app_log_level"] == "TRACE"
        assert settings["app_log_json"] and settings["transaction_trace_logging"]
        if settings["bds_enabled"]:
            assert settings["bds"]["rpc_url"] == node.rpc_url
            assert settings["bds"]["password_file"] == str(db.password_file)
            assert settings["bds"]["port"] == db.port
