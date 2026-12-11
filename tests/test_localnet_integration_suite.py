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


def test_native_parser_selects_malachite_by_default():
    parser = e2e.build_parser()
    assert parser.parse_args([]).engine == "malachite"
    assert parser.parse_args(["--engine", "cometbft"]).engine == "cometbft"


def test_native_runs_started_in_the_same_second_get_separate_private_homes(tmp_path, monkeypatch):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    started_at = e2e.datetime(2026, 12, 11, tzinfo=e2e.UTC)
    monkeypatch.setattr(e2e, "datetime", SimpleNamespace(now=lambda zone: started_at))
    first = e2e.MalachiteE2ERunner(e2e.build_parser().parse_args([]))
    second = e2e.MalachiteE2ERunner(e2e.build_parser().parse_args([]))

    assert first.output_dir != second.output_dir
    assert first.output_dir.is_dir() and second.output_dir.is_dir()
    assert first.output_dir.stat().st_mode & 0o077 == 0
    assert second.output_dir.stat().st_mode & 0o077 == 0


def test_native_run_cannot_reuse_an_existing_run_directory(tmp_path, monkeypatch):
    args = e2e.build_parser().parse_args(["--resume-dir", str(tmp_path)])
    runner = e2e.MalachiteE2ERunner(args)
    base_run = AsyncMock(return_value=0)
    monkeypatch.setattr(e2e.E2ERunner, "run", base_run)

    with pytest.raises(e2e.E2EError, match="--resume-dir"):
        asyncio.run(runner.run())
    base_run.assert_not_awaited()


def test_malachite_full_inventory_accounts_for_every_legacy_phase():
    from localnet_malachite_e2e import native_phase_inventory

    coverage = native_phase_inventory("full", intentkit_enabled=False)
    assert list(coverage) == phase_names("full")
    assert coverage["03-contract-functionality"] == {"kind": "shared"}
    assert coverage["20-quorum-recovery"] == {"kind": "native"}
    assert coverage["03-intentkit-x402"]["kind"] == "optional"
    assert all(item.get("reason") for item in coverage.values() if item["kind"] == "optional")


@pytest.mark.parametrize("failure", ["stabilization", "cleanup"])
def test_native_summary_marks_failures_outside_a_phase(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(e2e, "OUTPUT_ROOT", tmp_path)
    runner = e2e.MalachiteE2ERunner(e2e.build_parser().parse_args([]))

    async def fail_outside_phase(self):
        if failure == "stabilization":
            raise e2e.E2EError(failure)
        (self.output_dir / "summary.json").write_text(json.dumps({"ok": True}))
        self.native = SimpleNamespace(close=AsyncMock(side_effect=e2e.E2EError(failure)))
        return 0

    monkeypatch.setattr(e2e.E2ERunner, "run", fail_outside_phase)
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


def test_focused_resume_loads_only_its_own_phase_history(tmp_path, monkeypatch):
    args = e2e.build_parser().parse_args(
        [
            "--suite",
            "intentkit-x402",
            "--intentkit-x402",
            "--start-phase",
            "03-intentkit-x402",
            "--resume-dir",
            str(tmp_path),
        ]
    )
    runner = e2e.E2ERunner(args)
    wallet = e2e.derive_wallet(42, "focused-resume")
    nodes = [
        SimpleNamespace(bds_node=i == 0, account_private_key=wallet.private_key) for i in range(5)
    ]
    monkeypatch.setattr(e2e, "build_nodes", lambda network: nodes)
    (tmp_path / "network.json").write_text(
        json.dumps(
            {
                "founder_key": wallet.private_key,
                "genesis_network": e2e.DEFAULT_GENESIS_NETWORK,
            }
        )
    )
    for name in EXPECTED[:-1]:
        (tmp_path / e2e.json_file_name(name)).write_text(
            json.dumps(
                {
                    "name": name,
                    "ok": True,
                    "started_at": "2026-11-03T00:00:00Z",
                    "ended_at": "2026-11-03T00:00:01Z",
                    "details": {"contract": "con_x402"},
                }
            )
        )
    runner.load_resume_context()
    assert [phase.name for phase in runner.phase_results] == EXPECTED[:-1]
    assert runner.contracts["x402_settlement"] == "con_x402"


def test_full_resume_recovers_all_smoke_contracts(tmp_path, monkeypatch):
    args = e2e.build_parser().parse_args(
        [
            "--suite",
            "full",
            "--start-phase",
            "03-contract-orchestration",
            "--resume-dir",
            str(tmp_path),
        ]
    )
    runner = e2e.E2ERunner(args)
    wallet = e2e.derive_wallet(42, "full-resume")
    nodes = [
        SimpleNamespace(bds_node=i == 0, account_private_key=wallet.private_key) for i in range(5)
    ]
    monkeypatch.setattr(e2e, "build_nodes", lambda network: nodes)
    (tmp_path / "network.json").write_text(
        json.dumps(
            {"founder_key": wallet.private_key, "genesis_network": e2e.DEFAULT_GENESIS_NETWORK}
        )
    )
    contracts = {
        "conflict": "con_e2e_conflict_abc",
        "patch_target": "con_e2e_patch_def",
        "allocation_guards": "con_e2e_alloc_ghi",
    }
    (tmp_path / e2e.json_file_name("02-xian-py-smoke")).write_text(
        json.dumps(
            {
                "name": "02-xian-py-smoke",
                "ok": True,
                "started_at": "2026-11-16T00:00:00Z",
                "ended_at": "2026-11-16T00:00:01Z",
                "details": {
                    "deployments": [{"label": f"deploy {name}"} for name in contracts.values()]
                },
            }
        )
    )
    runner.load_resume_context()
    assert runner.contracts == contracts


def test_resume_smoke_contracts_ignores_unrelated_or_missing_labels():
    assert e2e.resume_smoke_contracts([{}, {"label": "fund wallet"}]) == {}
    assert e2e.resume_smoke_contracts([]) == {}


@pytest.mark.parametrize(
    "catchup_hashes,expected_hash", [([], "conflict-tx"), (["old", "latest"], "latest")]
)
def test_resume_restores_product_contracts_and_latest_event(
    tmp_path, monkeypatch, catchup_hashes, expected_hash
):
    runner = e2e.E2ERunner(e2e.build_parser().parse_args(["--resume-dir", str(tmp_path)]))
    artifacts = {
        "03-contract-orchestration": {"contracts": {"currency_probe": "con_probe"}},
        "03-atomic-rollback": {"contract": "con_rollback"},
        "03-x402-exact": {"contract": "con_payment"},
        "06-conflict-invalid": {
            "conflict_contract": "con_conflict",
            "winning_tx_hash": "conflict-tx",
        },
        "07-dex-mixed": {
            "scenario_summary": {
                "contracts": {
                    "token_a": "con_a",
                    "token_b": "con_b",
                    "pairs": "con_pairs",
                    "dex": "con_dex",
                },
                "pair_id": "a_b",
            }
        },
        "09-bds-catchup": {"catchup_tx_hashes": catchup_hashes},
    }
    monkeypatch.setattr(runner, "_load_resume_json", lambda name: {"details": artifacts[name]})
    runner._load_resume_contracts(set(artifacts))
    runner._load_resume_event_hashes(set(artifacts))
    assert runner.contracts == {
        "currency_probe": "con_probe",
        "atomic_rollback": "con_rollback",
        "x402_settlement": "con_payment",
        "conflict": "con_conflict",
        "dex_token_a": "con_a",
        "dex_token_b": "con_b",
        "dex_pairs": "con_pairs",
        "dex_router": "con_dex",
        "dex_pair_id": "a_b",
    }
    assert runner.sample_event_tx_hash == expected_hash
    runner._load_resume_contracts(set())
    runner._load_resume_event_hashes(set())
    assert runner.sample_event_tx_hash == expected_hash
