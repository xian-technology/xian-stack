"""CI qualifies the packaged validator image on main and on release tags."""

from pathlib import Path

ROOT = Path(__file__).absolute().parents[1]
WORKFLOW = ROOT / ".github/workflows/validator-rehearsal.yml"


def steps(text):
    return text.split("\n    steps:\n", 1)[1]


def test_rehearsal_runs_on_main_release_tags_and_manual_dispatch():
    text = WORKFLOW.read_text()
    assert '  push:\n    branches: [main]\n    tags: ["v*"]\n' in text
    assert "  workflow_dispatch:\n" in text
    assert "pull_request" not in text
    assert "permissions:\n  contents: read\n" in text


def test_rehearsal_builds_the_release_manifest_pins_and_runs_both_profiles():
    body = steps(WORKFLOW.read_text())
    checkout = body.index("uses: ./xian-stack/.github/actions/checkout-localnet")
    assert "wallet: 'true'" in body[checkout:]
    rehearsal = body.index("make validator-e2e VALIDATOR_STRICT=1")
    assert checkout < rehearsal
    script = (ROOT / "scripts/validator_rehearsal.py").read_text()
    assert "for profile in (GenesisProfile.STANDARD, GenesisProfile.MATRICT):" in script


def test_rehearsal_caches_image_layers_in_the_actions_cache():
    body = steps(WORKFLOW.read_text())
    assert body.index("uses: docker/setup-buildx-action@") < body.index("make validator-e2e")
    assert body.index("uses: crazy-max/ghaction-github-runtime@") < body.index("make validator-e2e")
    assert "XIAN_VALIDATOR_CACHE_FROM: type=gha,scope=xian-validator\n" in body
    assert "XIAN_VALIDATOR_CACHE_TO: type=gha,mode=max,scope=xian-validator\n" in body


def test_rehearsal_uploads_only_its_own_log():
    body = steps(WORKFLOW.read_text())
    upload = body.split("uses: actions/upload-artifact@", 1)[1]
    assert "path: xian-stack/.artifacts/validator-rehearsal.log\n" in upload
    assert ".localnet" not in body
