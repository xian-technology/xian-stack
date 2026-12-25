"""A rehearsal runs the release build on a commit that has no tag yet, and publishes nothing."""

import re
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).absolute().parents[1] / ".github/workflows/release.yml"
RELEASE_ONLY = "if: github.event_name == 'push'"


def jobs():
    text = WORKFLOW.read_text().split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([a-z][a-z-]*):\n", text, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def steps(body):
    return re.split(r"\n      - ", body)[1:]


def test_only_a_pushed_tag_publishes():
    publishing = {name: body for name, body in jobs().items() if ": write" in body}
    assert set(publishing) == {"publish-images", "github-release"}
    assert f"\n    {RELEASE_ONLY}\n" in publishing["github-release"]
    gated = {
        step.splitlines()[0] for step in steps(publishing["publish-images"]) if RELEASE_ONLY in step
    }
    assert gated == {
        "name: Log in to GHCR",
        "name: Install cosign",
        "name: Sign integrated image",
        "name: Sign release assets",
    }
    for step in steps(publishing["publish-images"]):
        if "cosign" in step or "docker/login-action" in step:
            assert RELEASE_ONLY in step


def test_a_rehearsal_writes_the_image_to_a_file_and_checks_that_file():
    text = WORKFLOW.read_text()
    assert text.count("push=true") == 1
    assert "&& 'type=image,push=true,rewrite-timestamp=true' ||" in text
    assert "|| 'type=oci,dest=/tmp/rehearsal/xian-node.tar,rewrite-timestamp=true' }}" in text
    archive = "github.event_name != 'push' && '--image-archive "
    assert archive in jobs()["publish-images"]
    assert archive in jobs()["verify-reproducibility"]


def test_the_run_title_names_the_rehearsed_tag():
    """release_rehearsal.py finds a rehearsal by this title."""
    assert "format('Rehearsal of {0}', inputs.rehearse_tag)" in WORKFLOW.read_text()


@pytest.mark.parametrize("name", ["release.yml", "release-diagnostics.yml"])
def test_every_way_to_create_the_release_shows_the_changelog(name):
    text = WORKFLOW.with_name(name).read_text()
    assert "xian-meta/.github/actions/check-release@" in text
    assert text.count("xian-meta/.github/actions/github-release@") == 1
    assert text.count("          notes: ${{ ") == 1
