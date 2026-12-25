import re
from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]


def job(text, name):
    body = text.split("\n  " + name + ":\n", 1)[1]
    return re.split(r"\n  [a-z][a-z0-9-]*:\n", body, maxsplit=1)[0]


def uploaded_paths(text):
    paths = []
    for block in re.split(r"\n      - ", text):
        if "uses: actions/upload-artifact@" not in block:
            continue
        lines = block.splitlines()
        for index, line in enumerate(lines):
            if not line.startswith("          path:"):
                continue
            value = line.split(":", 1)[1].strip()
            if value != "|":
                paths.append(value)
                continue
            for candidate in lines[index + 1 :]:
                if not candidate.startswith("            "):
                    break
                paths.append(candidate.strip())
    return paths


def test_scheduled_safety_runs_native_localnet_and_uploads_only_public_proof():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    release = job(text, "release-safety-localnet")
    assert "run: ./scripts/release-safety.sh --skip-repo-validation" in release
    assert "--network .localnet/network.json" not in release
    assert uploaded_paths(release) == ["xian-stack/.artifacts/public-localnet-e2e"]


def test_native_ci_restores_pinned_ignored_rust_wheel_inputs():
    action = (ROOT / ".github/actions/checkout-localnet/action.yml").read_text()
    restore = "scripts/release_rust_inputs.py"
    assert action.index("path: xian-contracting") < action.index(restore)
    assert '--manifest "$STACK_RELEASE_MANIFEST"' in action[action.index(restore) :]

    validate = (ROOT / ".github/workflows/validate.yml").read_text()
    checkout = "uses: ./xian-stack/.github/actions/checkout-localnet"
    for name, run in (("validate", "cargo audit"), ("smoke", "make smoke")):
        steps = job(validate, name)
        assert steps.index(checkout) < steps.index(run)
        assert "checkout -B" not in steps
        assert "report_workspace_shas.py --workspace-root ." in steps


def test_every_checkout_of_the_node_compares_its_lockfile_with_the_manifest():
    action = (ROOT / ".github/actions/checkout-localnet/action.yml").read_text()
    check = action.split("- name: Check the pinned node lockfile\n", 1)[1].split("\n    - ", 1)[0]
    assert action.index("path: xian-abci\n") < action.index(check)
    assert "steps.manifest.outputs.malachite_cargo_lock_sha256" in check
    assert "working-directory: xian-abci/malachite-node" in check
    assert 'Cargo.lock" | sha256sum -c -' in check
    assert "\n      if:" not in check


def test_network_workflows_never_upload_raw_runtime_or_stage_directories():
    for name in ["localnet-safety.yml", "release.yml"]:
        text = (ROOT / ".github/workflows" / name).read_text()
        paths = uploaded_paths(text)
        assert paths
        for path in paths:
            assert ".localnet/" not in path
            assert path not in ("xian-stack/.artifacts/localnet-e2e",)
        assert "export_localnet_public_proof.py" in text
        assert any("public-localnet" in path for path in paths)


def test_manual_and_scheduled_safety_runs_share_one_network_slot():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    assert "(github.event_name == 'push' || github.event_name == 'pull_request')" in text
    assert "&& github.run_id || 'shared'" in text
    assert "cancel-in-progress: false" in text


def test_localnet_dispatch_covers_main_and_allows_manual_suite_selection():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    assert "  push:\n    branches: [main]" in text
    assert "  pull_request:\n    branches: [main]" in text
    assert 'cron: "17 2 * * *"' in text
    assert "default: full" in text and "options: [core, full, upgrade]" in text
    assert "github.event_name == 'pull_request' && 'core' || inputs.suite ||" in text
    assert "run: make localnet-e2e LOCALNET_E2E_SUITE=core" in text
    assert "if: env.SUITE == 'core'" in text and "if: env.SUITE == 'full'" in text
    assert "if: env.SUITE == 'upgrade'" in text
    assert "run: make localnet-e2e LOCALNET_E2E_SUITE=upgrade" in text
    assert "wallet: 'true'" in text
    assert "products: ${{ env.SUITE == 'full' && 'true' || 'false' }}" in text


def test_the_daily_run_is_the_full_suite():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    assert re.findall(r'^    - cron: "(.+)"$', text, re.MULTILINE) == ["17 2 * * *"]
    assert "&& 'core' || inputs.suite || 'full' }}" in text


def test_the_release_gate_uses_the_qualified_node_and_can_build_the_test_protocol():
    gate = job((ROOT / ".github/workflows/release.yml").read_text(), "release-safety")
    run = "./scripts/release-safety.sh --skip-repo-validation"
    assert f'LOCALNET_E2E_NODE_BIN="${{XIAN_MALACHITE_E2E_NODE_BIN}}" {run}' in gate
    assert "LOCALNET_E2E_BUILD=0" not in gate


def test_validate_smoke_includes_nested_branch_names():
    text = (ROOT / ".github/workflows/validate.yml").read_text()
    assert '  push:\n    branches: ["**"]' in text
    assert "run: make smoke" in job(text, "smoke")
