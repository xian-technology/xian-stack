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
    assert re.search(
        r"^concurrency:\n  group: xian-stack-network-safety\n  cancel-in-progress: false\n",
        text,
        re.MULTILINE,
    )
