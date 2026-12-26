from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from localnet_e2e_support import E2EError

PhaseCallable = Callable[[], Coroutine[Any, Any, dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class PhaseSpec:
    name: str
    method_name: str
    uses_session: bool = True


PHASE_SPECS: tuple[PhaseSpec, ...] = (
    PhaseSpec("00-bootstrap", "bootstrap"),
    PhaseSpec("01-health", "health_phase"),
    PhaseSpec("02-abci-consistency", "abci_consistency_phase"),
    PhaseSpec("02-ed25519-genesis", "signature_phase"),
    PhaseSpec("02-xian-py-smoke", "xian_py_smoke"),
    PhaseSpec("02-block-cadence", "block_cadence_phase"),
    PhaseSpec("03-contract-orchestration", "contract_orchestration_phase"),
    PhaseSpec("03-contract-payment", "contract_payment_phase"),
    PhaseSpec("03-contract-functionality", "contract_functionality_phase"),
    PhaseSpec("03-atomic-rollback", "atomic_rollback_phase"),
    PhaseSpec("03-x402-exact", "x402_exact_phase"),
    PhaseSpec("03-intentkit-x402", "intentkit_x402_phase"),
    PhaseSpec("04-periodic-load", "periodic_load"),
    PhaseSpec("05-burst-load", "burst_phase", uses_session=False),
    PhaseSpec("06-conflict-invalid", "conflict_phase"),
    PhaseSpec("07-dex-mixed", "dex_phase", uses_session=False),
    PhaseSpec("07-dex-automation-recovery", "dex_automation_recovery_phase"),
    PhaseSpec("08-throughput-mix", "throughput_mix_phase", uses_session=False),
    PhaseSpec("08-simulator-load", "simulator_phase"),
    PhaseSpec("09-bds-chain-continuity", "bds_chain_continuity_phase"),
    PhaseSpec("10-retrieval-surfaces", "retrieval_phase"),
    PhaseSpec("11-determinism", "determinism_phase"),
    PhaseSpec("11-storage-scan-determinism", "storage_scan_phase"),
    PhaseSpec("12-governed-fees", "governed_fees_phase"),
    PhaseSpec("12-validator-governance", "validator_governance_phase"),
    PhaseSpec("13-state-patch", "state_patch_phase"),
    PhaseSpec("14-logging", "logging_phase"),
    PhaseSpec("15-native-xian-matrict", "matrict_phase"),
    PhaseSpec("16-block-ordering", "block_ordering_phase"),
    PhaseSpec("17-chaos-convergence", "chaos_convergence_phase"),
    PhaseSpec("18-soak-abuse", "soak_abuse_phase"),
    PhaseSpec("19-crash-recovery", "crash_recovery_phase"),
    PhaseSpec("20-quorum-recovery", "quorum_recovery_phase"),
    PhaseSpec("21-observer-catchup", "observer_catchup_phase"),
    PhaseSpec("23-committed-nonce", "committed_nonce_phase"),
    PhaseSpec("24-accounting-invariants", "accounting_invariants_phase"),
    PhaseSpec("25-block-limits", "block_limits_phase"),
    PhaseSpec("26-replay-determinism", "replay_checkpoint_phase"),
    PhaseSpec("26-native-app-replay", "native_app_replay_phase"),
    PhaseSpec("27-live-pruning", "live_pruning_phase"),
    PhaseSpec("28-protocol-upgrade", "protocol_upgrade_phase"),
)

DEFAULT_SUITE = "core"
# Keep 27000–27032 below Linux's dynamic ports even when a validator
# stops and outbound connections can take its temporarily free listener.
DEFAULT_PORT_OFFSET = -10_000
FULL_PHASES = {phase.name: phase for phase in PHASE_SPECS}


def full_phases(*names: str) -> tuple[PhaseSpec, ...]:
    return tuple(FULL_PHASES[name] for name in names)


STARTUP_PHASES = full_phases("00-bootstrap", "01-health", "02-abci-consistency")

SUITES = {
    "core": (
        *STARTUP_PHASES,
        *full_phases(
            "03-contract-payment",
            "09-bds-chain-continuity",
            "12-governed-fees",
            "15-native-xian-matrict",
            "16-block-ordering",
            "19-crash-recovery",
            "20-quorum-recovery",
            "21-observer-catchup",
            "23-committed-nonce",
        ),
    ),
    "full": PHASE_SPECS,
    "dex": (
        *STARTUP_PHASES,
        *full_phases("07-dex-mixed", "07-dex-automation-recovery"),
    ),
    "x402": (*STARTUP_PHASES, *full_phases("03-x402-exact")),
    "intentkit-x402": (
        *STARTUP_PHASES,
        *full_phases("03-x402-exact", "03-intentkit-x402"),
    ),
    "upgrade": (*STARTUP_PHASES, *full_phases("28-protocol-upgrade")),
    "load": (
        *STARTUP_PHASES,
        *full_phases(
            "02-xian-py-smoke",
            "04-periodic-load",
            "05-burst-load",
            "06-conflict-invalid",
            "08-throughput-mix",
            "18-soak-abuse",
        ),
    ),
}


def suite_phases(suite: str = "full") -> tuple[PhaseSpec, ...]:
    try:
        return SUITES[suite]
    except KeyError:
        raise ValueError(f"unknown E2E suite: {suite}") from None


def phase_names(suite: str = "full") -> list[str]:
    return [phase.name for phase in suite_phases(suite)]


def validate_suite(suite: str, *, intentkit_enabled: bool, test_build: bool) -> None:
    if suite == "intentkit-x402" and not intentkit_enabled:
        raise E2EError("intentkit-x402 suite requires --intentkit-x402")
    if intentkit_enabled and suite not in {"full", "intentkit-x402"}:
        raise E2EError("--intentkit-x402 requires the intentkit-x402 or full suite")
    # The upgrade needs a test-protocols vm-core build (localnet_protocol_upgrade.py).
    if "28-protocol-upgrade" in phase_names(suite) and not test_build:
        raise E2EError(f"the {suite} suite needs --test-protocol-app-bin or --build")


def required_phase(name: str, *, suite: str) -> bool:
    return suite != "full" or name != "03-intentkit-x402"


def bind_phase(runner: Any, phase: PhaseSpec, session: Any) -> PhaseCallable:
    method = getattr(runner, phase.method_name)
    if phase.uses_session:
        return lambda: method(session)
    return method


def bind_phase_sequence(
    runner: Any,
    session: Any,
    *,
    suite: str = "full",
) -> list[tuple[str, PhaseCallable]]:
    return [(phase.name, bind_phase(runner, phase, session)) for phase in suite_phases(suite)]
