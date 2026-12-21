"""Generate a candidate from exact sibling sources and check the loaded image."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import validator_manifest as candidate

ROOT = Path(__file__).parents[1]


@pytest.fixture
def roots(tmp_path, monkeypatch):
    stack = tmp_path / "xian-stack"
    for repo, names in candidate.INPUTS.items():
        for name in names:
            target = tmp_path / repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if repo == "xian-stack":
                shutil.copy(ROOT / name, target)
            else:
                if not target.suffix:
                    target.mkdir()
                    target /= "lib.rs"
                target.write_bytes(name.encode())
    monkeypatch.chdir(stack)
    monkeypatch.delenv("XIAN_ABCI_DIR", raising=False)
    monkeypatch.delenv("XIAN_CONTRACTING_DIR", raising=False)
    return tmp_path


def run(monkeypatch, *params):
    monkeypatch.setattr(sys, "argv", ["validator_manifest.py", *map(str, params)])
    candidate.main()


@pytest.fixture
def generate(roots, monkeypatch, capsysbinary):
    def generate(*args):
        run(monkeypatch, "generate", *args)
        return capsysbinary.readouterr().out

    return generate


def test_native_manifest_uses_current_build_inputs(generate, roots):
    first = generate()
    assert first == generate()
    recipe = json.loads(first)
    assert recipe["runtime"] == "native" and recipe["schema_version"] == 1
    assert recipe["consensus"] == {"engine": "malachite"}
    assert recipe["images"] == {"validator": "xian-validator"}
    assert set(recipe["components"]) == {"xian-stack", "xian-abci", "xian-contracting"}
    for crate in ("malachite-node", "native-app"):
        lock = (roots / "xian-abci" / crate / "Cargo.lock").read_bytes()
        assert recipe["build"][crate + "_lock_sha256"] == hashlib.sha256(lock).hexdigest()
    for image in ("rust_image", "runtime_image"):
        assert "@sha256:" in recipe["build"][image]


def test_only_copied_content_matters(roots, generate):
    previous = generate()
    (roots / "xian-stack/README.md").write_text("unrelated")
    assert previous == generate()
    for path in (
        "xian-stack/docker/malachite/run-validator.sh",
        "xian-abci/native-app/src/lib.rs",
        "xian-abci/malachite-node/Cargo.lock",
        "xian-contracting/packages/xian-matrict/native/lib.rs",
        "xian-contracting/src/contracting/contracts/submission_source.s.py",
    ):
        (roots / path).write_bytes(b"edited")
        output = generate()
        assert output != previous
        previous = output


def test_strict_scope(roots, generate):
    for repo in candidate.INPUTS:
        git = ["git", "-C", roots / repo]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run(
            [
                *git,
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "commit.gpgSign=false",
                "commit",
                "-qm",
                "test",
            ],
            check=True,
        )
    baseline = generate()
    (roots / "xian-stack/unrelated").touch()
    assert generate("--strict") == baseline
    path = roots / "xian-abci/native-app/src/new.rs"
    path.touch()
    with pytest.raises(SystemExit):
        generate("--strict")
    path.unlink()
    assert generate("--strict") == baseline
    (roots / "xian-contracting/packages/xian-vm-core/src/lib.rs").write_text("edited")
    with pytest.raises(SystemExit):
        generate("--strict")


def test_reject_indirect_or_missing_inputs(roots, generate):
    source = roots / "xian-abci/native-app/src"
    (source / "subdir").mkdir()
    generate()
    link = source / "link"
    link.symlink_to(source)
    with pytest.raises(SystemExit):
        generate()
    link.unlink()
    lock = roots / "xian-abci/native-app/Cargo.lock"
    lock.unlink()
    with pytest.raises(SystemExit):
        generate()
    lock.symlink_to(source / "lib.rs")
    with pytest.raises(SystemExit):
        generate()


def test_reject_wrong_recipe(roots, generate):
    with pytest.raises(SystemExit):
        generate("--dockerfile", str(roots / "other.Dockerfile"))


def test_reject_unpinned_builder(roots, generate):
    dockerfile = roots / "xian-stack" / candidate.DOCKERFILE
    dockerfile.write_text(dockerfile.read_text().replace("@sha256:", "@wrong:"))
    with pytest.raises(SystemExit):
        generate()


@pytest.fixture
def native_version():
    return {"text": "xian-replay 0.12.1\nsupported_protocols: [1]\ntest_protocols: []\n"}


@pytest.fixture
def image(generate, monkeypatch, native_version):
    raw = generate()
    digest = hashlib.sha256(raw).hexdigest()
    metadata = {
        "Id": "sha256:example",
        "Os": "linux",
        "Config": {
            "Entrypoint": ["/usr/local/bin/xian-validator"],
            "User": "10001:10001",
            "Labels": {
                "io.xian.runtime": "native",
                "org.xian.consensus.engine": "malachite",
                "io.xian.release.manifest-sha": digest,
            },
        },
    }

    def inspect(command, **options):
        if command[:2] == ["docker", "run"]:
            assert command == [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "/usr/local/bin/xian-replay",
                "candidate",
                "--version",
            ]
            assert options == {"text": True}
            return native_version["text"]
        assert command == ["docker", "image", "inspect", "candidate"]
        return json.dumps([metadata])

    monkeypatch.setattr(subprocess, "check_output", inspect)
    return raw, metadata


def test_build_consumes_exact_snapshot_and_verifies_image(roots, monkeypatch, image):
    raw, metadata = image
    output = roots / "selected.json"
    runs = []

    def build(command, cwd, check):
        assert check and command[:3] == ["docker", "buildx", "build"]
        assert "VALIDATOR_MANIFEST_SHA256=" + hashlib.sha256(raw).hexdigest() in command
        assert cwd != roots / "xian-stack"
        assert not (cwd / "home").exists()
        assert f"xian-abci={cwd.parent / 'xian-abci'}" in command
        assert f"xian-contracting={cwd.parent / 'xian-contracting'}" in command
        runs.append(command)

    (roots / "xian-stack/home").mkdir()
    monkeypatch.setattr(subprocess, "run", build)
    for _ in range(2):
        run(monkeypatch, "build", "--image", "candidate", "--manifest", output)
        assert output.read_bytes() == raw
    assert len(runs) == 2
    run(monkeypatch, "build", "--image", "candidate")
    assert len(runs) == 3
    output.write_bytes(raw + b"\n")
    for action in ("build", "verify"):
        with pytest.raises(SystemExit):
            run(monkeypatch, action, "--image", "candidate", "--manifest", output)
    assert len(runs) == 3
    assert output.read_bytes() == raw + b"\n"
    metadata["Config"]["Labels"] = None
    output.unlink()
    with pytest.raises(SystemExit):
        run(monkeypatch, "build", "--image", "candidate", "--manifest", output)
    assert not output.exists()


@pytest.mark.parametrize("jobs", [None, "3"])
def test_build_forwards_the_cargo_job_limit(roots, monkeypatch, image, jobs):
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda command, cwd, check: commands.append(command))
    if jobs is None:
        monkeypatch.delenv("CARGO_BUILD_JOBS", raising=False)
    else:
        monkeypatch.setenv("CARGO_BUILD_JOBS", jobs)
    run(monkeypatch, "build", "--image", "candidate")
    arguments = [value for value in commands[0] if value.startswith("CARGO_BUILD_JOBS=")]
    assert arguments == ([] if jobs is None else [f"CARGO_BUILD_JOBS={jobs}"])
    builder = (ROOT / "docker/xian-validator.Dockerfile").read_text().split("AS validator")[0]
    assert "\nARG CARGO_BUILD_JOBS\n" in builder


@pytest.mark.parametrize("cache", [False, True])
def test_build_forwards_the_buildx_layer_cache(roots, monkeypatch, image, cache):
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda command, cwd, check: commands.append(command))
    for name in ("XIAN_VALIDATOR_CACHE_FROM", "XIAN_VALIDATOR_CACHE_TO"):
        monkeypatch.delenv(name, raising=False)
    if cache:
        monkeypatch.setenv("XIAN_VALIDATOR_CACHE_FROM", "type=gha,scope=validator")
        monkeypatch.setenv("XIAN_VALIDATOR_CACHE_TO", "type=gha,mode=max,scope=validator")
    run(monkeypatch, "build", "--image", "candidate")
    pairs = list(zip(commands[0], commands[0][1:]))
    cached = [pair for pair in pairs if pair[0] in ("--cache-from", "--cache-to")]
    assert cached == (
        [
            ("--cache-from", "type=gha,scope=validator"),
            ("--cache-to", "type=gha,mode=max,scope=validator"),
        ]
        if cache
        else []
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("User", "0:0"),
        ("Entrypoint", ["xian-abci"]),
        ("Cmd", ["other"]),
        ("Os", "other"),
        ("io.xian.runtime", "integrated"),
        ("io.xian.release.manifest-sha", "0" * 64),
        ("org.xian.consensus.engine", "other"),
    ],
)
def test_verify_matches_exact_metadata(roots, monkeypatch, image, field, value):
    raw, metadata = image
    output = roots / "selected.json"
    output.write_bytes(raw)
    command = ("verify", "--image", "candidate", "--manifest", output)
    run(monkeypatch, *command)
    config = metadata["Config"]
    if field == "Os":
        metadata[field] = value
    elif "." in field:
        config["Labels"][field] = value
    else:
        config[field] = value
    with pytest.raises(SystemExit):
        run(monkeypatch, *command)


@pytest.mark.parametrize(
    "text",
    ["xian-replay 0.12.1\n", "supported_protocols: [1, 2]\ntest_protocols: [2]\n"],
)
def test_verify_refuses_a_binary_without_release_protocols(
    roots, monkeypatch, image, native_version, text
):
    raw, _ = image
    output = roots / "selected.json"
    output.write_bytes(raw)
    command = ("verify", "--image", "candidate", "--manifest", output)
    run(monkeypatch, *command)
    native_version["text"] = text
    with pytest.raises(SystemExit):
        run(monkeypatch, *command)


def test_make_binds_native_manifest():
    output = subprocess.check_output(
        ["make", "-n", "validator-build", "VALIDATOR_STRICT=1", "VALIDATOR_MANIFEST=out.json"],
        cwd=ROOT,
        text=True,
    )
    assert "validator_manifest.py build" in output and "--strict" in output
    assert '--manifest "out.json"' in output
    recipe = (ROOT / "docker/xian-validator.Dockerfile").read_text()
    assert "io.xian.release.manifest-sha=${VALIDATOR_MANIFEST_SHA256}" in recipe
    assert "io.xian.runtime=native" in recipe
    assert "org.xian.consensus.engine=malachite" in recipe
