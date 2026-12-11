import re
import textwrap
from pathlib import Path

import pytest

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
    assert "protocol-safety-localnet:" not in text
    assert "!inputs.replay_run_id && !inputs.replay_corpus_ref" in release
    assert "run: ./scripts/release-safety.sh --skip-repo-validation" in release
    assert "--network .localnet/network.json" not in release
    assert uploaded_paths(release) == ["xian-stack/.artifacts/public-localnet-e2e"]
    replay = job(text, "replay-architecture")
    assert "needs: import-replay-corpus" in replay
    assert "always()" in replay and "inputs.replay_run_id != ''" in replay
    assert "!cancelled()" in replay


def test_native_ci_restores_pinned_ignored_rust_wheel_inputs():
    action = (ROOT / ".github/actions/checkout-localnet/action.yml").read_text()
    restore = "scripts/release_rust_inputs.py"
    assert action.index("path: xian-contracting") < action.index(restore)
    assert '--manifest "$STACK_RELEASE_MANIFEST"' in action[action.index(restore) :]

    validate = (ROOT / ".github/workflows/validate.yml").read_text()
    assert job(validate, "validate").index(restore) < job(validate, "validate").index("cargo audit")
    assert job(validate, "smoke").index(restore) < job(validate, "smoke").index("make smoke")
    for name in ("validate", "smoke"):
        steps = job(validate, name)
        assert "checkout -B" not in steps
        assert "report_workspace_shas.py --workspace-root ." in steps


def test_network_workflows_never_upload_raw_runtime_or_stage_directories():
    for name in ["localnet-safety.yml", "release.yml"]:
        text = (ROOT / ".github/workflows" / name).read_text()
        paths = uploaded_paths(text)
        assert paths
        for path in paths:
            assert ".localnet/" not in path
            assert path not in (
                "xian-stack/.artifacts/localnet-e2e",
                "xian-stack/.artifacts/localnet-protocol-safety",
            )
        assert "export_localnet_public_proof.py" in text
        assert any("public-localnet" in path for path in paths)


def test_manual_and_scheduled_safety_runs_share_one_network_slot():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    assert re.search(
        r"^concurrency:\n  group: xian-stack-network-safety\n  cancel-in-progress: false\n",
        text,
        re.MULTILINE,
    )


def test_replay_ref_inputs_are_immutable_and_both_digests_are_exposed():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    for name in ("replay_corpus_ref", "replay_archive_sha256", "replay_manifest_sha256"):
        assert re.search(r"^      " + name + r":$", text, re.MULTILINE)
    assert "immutable 40-hex" in text
    assert "archive SHA256" in text and "manifest SHA256" in text


def test_any_replay_input_prevents_the_network_job():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "release-safety-localnet")
    condition = re.search(r"^    if: (.+)$", body, re.MULTILINE)[1]
    for field in (
        "replay_run_id",
        "replay_corpus_ref",
        "replay_archive_sha256",
        "replay_manifest_sha256",
    ):
        assert "!inputs." + field in condition
    assert "||" not in condition


def test_ref_import_validates_before_data_checkout_and_uploads_only_validated_files():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "import-replay-corpus")
    assert body.index("replay_corpus_bridge.py validate-inputs") < body.index(
        "path: incoming-corpus"
    )
    assert "ref: ${{ inputs.replay_corpus_ref }}" in body
    assert "persist-credentials: false" in body
    for field in (
        "REPLAY_RUN_ID",
        "REPLAY_CORPUS_REF",
        "REPLAY_ARCHIVE_SHA256",
        "REPLAY_MANIFEST_SHA256",
    ):
        assert field + ": ${{ inputs." in body
    assert "replay_corpus_bridge.py import" in body
    assert "--input incoming-corpus --output corpus" in body
    assert "--proof-output replay-import-proof.json" in body
    paths = uploaded_paths(body)
    assert paths == ["corpus/", "replay-import-proof.json"]
    # User-provided strings enter only through env/action arguments, never shell code.
    shell = "\n".join(line for line in body.splitlines() if line.startswith("          python"))
    assert "${{" not in shell


def test_historical_replays_accept_only_successful_import_or_unmixed_prior_run():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "replay-architecture")
    assert "needs: import-replay-corpus" in body
    assert "needs.release-safety-localnet.result" not in body
    assert "needs.import-replay-corpus.result == 'success'" in body
    assert "inputs.replay_run_id != '' && !inputs.replay_corpus_ref" in body
    assert "!inputs.replay_archive_sha256 && !inputs.replay_manifest_sha256" in body
    assert re.search(r"^      max-parallel: 1$", body, re.MULTILINE)


def test_encrypted_replay_decrypts_only_with_the_reviewed_helper_and_scoped_secret():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "replay-architecture")
    assert "path: workflow-tools" in body and "ref: ${{ github.sha }}" in body
    assert "run: python -m pip install PyNaCl==1.6.2" in body
    assert body.count("secrets.XIAN_REPLAY_CORPUS_TEST_KEY") == 1
    decrypt = body.split("      - name: Decrypt privately", 1)[1].split("      - name:", 1)[0]
    assert "if: ${{ inputs.replay_corpus_ref }}" in decrypt
    assert "workflow-tools/scripts/replay_corpus_bridge.py decrypt" in decrypt
    assert '--input "$INPUT_CORPUS" --output "$PRIVATE_CORPUS"' in decrypt
    assert "--key-file" not in decrypt
    assert "format('{0}/xian-replay-private', runner.temp)" in body


def test_encrypted_results_never_upload_plaintext_or_raw_diagnostics_and_always_clean_up():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "replay-architecture")
    public = body.split("      - name: Upload replay results", 1)[1].split("      - name:", 1)[0]
    assert "container.log" not in public
    assert "/home" not in public and "results.jsonl" not in public
    assert "architecture-applications\n" not in public
    raw = body.split("      - name: Upload ordinary replay diagnostics only", 1)[1].split(
        "      - name:", 1
    )[0]
    assert "always() && !inputs.replay_corpus_ref" in raw
    cleanup = body.split("      - name: Remove private plaintext and raw replay diagnostics", 1)[1]
    assert "always() && inputs.replay_corpus_ref" in cleanup
    assert "shutil.rmtree(os.environ['PRIVATE_CORPUS']" in cleanup
    assert "('home', 'hooks')" in cleanup and "'container.log'" in cleanup


def test_current_replay_keeps_v2_block_verification_without_invoking_archival_v1_observers():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "replay-architecture")
    assert "localnet_replay_corpus.py" in body
    assert '--corpus "$XIAN_REPLAY_CORPUS" --image xian-replay:local' in body
    assert "application_runner.py" not in body
    assert "architecture-applications" not in body
    assert "native-metered" not in body
    paths = uploaded_paths(body)
    assert "xian-stack/.artifacts/architecture-replay/result.json" in paths
    assert "replay-transport-proof.json" in paths


def replay_step():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    return (
        job(text, "replay-architecture")
        .split("      - name: Re-execute every source block and compare outcomes", 1)[1]
        .split("      - name:", 1)[0]
    )


def test_native_runtime_uses_capture_refs_but_portable_replay_uses_workflow_revision():
    text = (ROOT / ".github/workflows/localnet-safety.yml").read_text()
    body = job(text, "replay-architecture")
    checkout = body.split("          path: workflow-tools", 1)[0].rsplit("      - name:", 1)[1]
    assert "if:" not in checkout, "Ordinary and encrypted archives both need portable tooling"
    assert "--file xian-stack/docker/xian-node.Dockerfile xian-stack" in body
    assert "ref: ${{ steps.corpus.outputs.xian_stack }}" in body
    assert "uv run python ../workflow-tools/scripts/localnet_replay_corpus.py" in replay_step()
    assert "XIAN_REPLAY_HARNESS_REVISION: ${{ github.sha }}" in replay_step()
    assert (
        "XIAN_REPLAY_RUNTIME_STACK_REVISION: ${{ steps.corpus.outputs.xian_stack }}"
        in replay_step()
    )


@pytest.mark.parametrize("invalid", [None, "harness", "runtime"])
def test_replay_result_records_distinct_validated_harness_and_runtime_refs(
    tmp_path, monkeypatch, invalid
):
    step = replay_step()
    marker = "python - <<'PY_PROVENANCE'\n"
    assert marker in step, "Public results must distinguish runtime and portable harness revisions"
    program = textwrap.dedent(step.split(marker, 1)[1].split("          PY_PROVENANCE", 1)[0])
    monkeypatch.chdir(tmp_path)
    result = tmp_path / ".artifacts/architecture-replay/result.json"
    result.parent.mkdir(parents=True)
    result.write_text('{"ok":true,"height":14,"app_hash":"untouched"}\n')
    harness, runtime = "1" * 40, "2" * 40
    monkeypatch.setenv("XIAN_REPLAY_HARNESS_REVISION", "bad" if invalid == "harness" else harness)
    monkeypatch.setenv(
        "XIAN_REPLAY_RUNTIME_STACK_REVISION", "bad" if invalid == "runtime" else runtime
    )
    if invalid:
        with pytest.raises(ValueError, match="revision"):
            exec(compile(program, "workflow-provenance", "exec"), {})
        assert result.read_text() == '{"ok":true,"height":14,"app_hash":"untouched"}\n'
    else:
        import json

        exec(compile(program, "workflow-provenance", "exec"), {})
        assert json.loads(result.read_text()) == {
            "ok": True,
            "height": 14,
            "app_hash": "untouched",
            "replay_harness_revision": harness,
            "runtime_stack_revision": runtime,
        }
