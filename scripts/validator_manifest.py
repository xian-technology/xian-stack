"""Build and check a native candidate from a private copy of the exact source inputs."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from release_protocols import check_native_version

DOCKERFILE = "docker/xian-validator.Dockerfile"
WRAPPER = "docker/malachite/run-validator.sh"
NODE_LOCK = "malachite-node/Cargo.lock"
APP_LOCK = "native-app/Cargo.lock"
CRATES = ("compiler-core", "contract-abi", "fastpath-core", "matrict", "numeric", "vm-core")
# Only hand BuildKit the files needed by this Dockerfile. No other workspace
# files, Git metadata, Python environments, build products or operator homes.
INPUTS = {
    "xian-stack": (DOCKERFILE, WRAPPER),
    "xian-abci": (
        "protos",
        "malachite-node/Cargo.toml",
        NODE_LOCK,
        "malachite-node/build.rs",
        "malachite-node/src",
        "malachite-node/transport",
        "malachite-node/patches",
        "native-app/Cargo.toml",
        APP_LOCK,
        "native-app/build.rs",
        "native-app/src",
        "src/abci/__init__.py",
    ),
    "xian-contracting": (
        *(f"packages/xian-{crate}/{path}" for crate in CRATES for path in ("Cargo.toml", "src")),
        "packages/xian-compiler-core/patches",
        "packages/xian-matrict/patches",
        "packages/xian-matrict/native",
        "packages/xian-vm-core/build.rs",
        "packages/xian-vm-core/vendor",
        "src/contracting/contracts/submission_source.s.py",
    ),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(document):
    return (json.dumps(document, sort_keys=True, indent=2) + "\n").encode()


def check_clean(root, paths):
    git = ["git", "-C", root]
    status = subprocess.check_output(
        [*git, "status", "--porcelain", "--ignored", "--untracked-files=all", "--", *paths]
    )
    if status:
        raise ValueError(f"uncommitted validator inputs in {root}: {status.decode()}")
    revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    print(root, revision, file=sys.stderr)


def paths_under(path):
    if path.resolve() != path:
        raise ValueError(f"unexpected symlink in validator inputs: {path}")
    if path.is_dir():
        yield from path.rglob("*")
    else:
        yield path


def stage(root, paths, output):
    hashes = {}
    for name in paths:
        for path in paths_under(root / name):
            if path.is_symlink():
                raise ValueError(f"unexpected symlink in validator inputs: {path}")
            if path.is_dir():
                continue
            if not path.is_file():
                raise ValueError(f"missing or invalid validator input: {path}")
            relative = path.relative_to(root)
            data = path.read_bytes()
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            hashes[relative.as_posix()] = sha(data)
    return hashes


def base_image(dockerfile, name):
    matches = re.findall(rf"^ARG {name}=(\S+@sha256:[0-9a-f]{{64}})$", dockerfile, re.M)
    if len(matches) != 1:
        raise ValueError(f"expected a pinned {name}")
    return matches[0]


def prepare(roots, directory, strict):
    sources = {}
    for repo, paths in INPUTS.items():
        root = roots[repo].resolve()
        if strict:
            check_clean(root, paths)
        sources[repo] = stage(root, paths, directory / repo)
    stack = sources["xian-stack"]
    abci = sources["xian-abci"]
    dockerfile = (directory / "xian-stack" / DOCKERFILE).read_text()
    return canonical(
        {
            "schema_version": 1,
            "runtime": "native",
            "consensus": {"engine": "malachite"},
            "images": {"validator": "xian-validator"},
            "components": {
                name: {"source_sha256": sha(canonical(hashes))} for name, hashes in sources.items()
            },
            "build": {
                "rust_image": base_image(dockerfile, "RUST_IMAGE"),
                "runtime_image": base_image(dockerfile, "RUNTIME_IMAGE"),
                "malachite-node_lock_sha256": abci[NODE_LOCK],
                "native-app_lock_sha256": abci[APP_LOCK],
                "dockerfile_sha256": stack[DOCKERFILE],
                "entrypoint_sha256": stack[WRAPPER],
            },
        }
    )


def check_image(image, manifest):
    [metadata] = json.loads(subprocess.check_output(["docker", "image", "inspect", image]))
    config = metadata["Config"]
    labels = config.get("Labels") or {}
    expected = {
        "org.xian.consensus.engine": "malachite",
        "io.xian.runtime": "native",
        "io.xian.release.manifest-sha": sha(manifest),
    }
    if any(labels.get(key) != value for key, value in expected.items()):
        raise ValueError("native validator image labels disagree with manifest")
    if (
        metadata["Os"] != "linux"
        or config["User"] != "10001:10001"
        or config["Entrypoint"] != ["/usr/local/bin/xian-validator"]
        or config.get("Cmd")
    ):
        raise ValueError("unexpected native validator image configuration")
    version = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--entrypoint",
            "/usr/local/bin/xian-replay",
            image,
            "--version",
        ],
        text=True,
    )
    check_native_version(version)
    print(metadata["Id"], sha(manifest))


def cargo_jobs_argument():
    """Pass the caller's Cargo job limit into the image build, if one is set."""
    jobs = os.environ.get("CARGO_BUILD_JOBS")
    return ["--build-arg", f"CARGO_BUILD_JOBS={jobs}"] if jobs else []


def layer_cache_arguments():
    """Pass the caller's buildx layer cache (for example type=gha in CI), if one is set."""
    return [
        argument
        for flag, name in (
            ("--cache-from", "XIAN_VALIDATOR_CACHE_FROM"),
            ("--cache-to", "XIAN_VALIDATOR_CACHE_TO"),
        )
        if (value := os.environ.get(name))
        for argument in (flag, value)
    ]


def build(directory, image, manifest):
    subprocess.run(
        [
            "docker",
            "buildx",
            "build",
            "--load",
            "--target",
            "validator",
            "--build-context",
            f"xian-abci={directory / 'xian-abci'}",
            "--build-context",
            f"xian-contracting={directory / 'xian-contracting'}",
            "--build-arg",
            f"VALIDATOR_MANIFEST_SHA256={sha(manifest)}",
            *cargo_jobs_argument(),
            *layer_cache_arguments(),
            "-t",
            image,
            "-f",
            DOCKERFILE,
            ".",
        ],
        cwd=directory / "xian-stack",
        check=True,
    )


def validate_existing(path, manifest):
    if path.read_bytes() != manifest:
        raise ValueError("manifest bytes differ from validator inputs")


def run(args):
    roots = {
        "xian-stack": args.dockerfile.resolve().parents[1],
        "xian-abci": args.xian_abci,
        "xian-contracting": args.xian_contracting,
    }
    if args.dockerfile.resolve() != roots["xian-stack"] / DOCKERFILE:
        raise ValueError(f"expected {DOCKERFILE}")
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        manifest = prepare(roots, directory, args.strict)
        if args.action == "generate":
            sys.stdout.buffer.write(manifest)
            return
        publish = args.manifest and not args.manifest.exists()
        if args.action == "verify" or (args.manifest and not publish):
            validate_existing(args.manifest, manifest)
        if args.action == "build":
            build(directory, args.image, manifest)
        check_image(args.image, manifest)
        if publish:
            with args.manifest.open("xb") as file:
                file.write(manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("generate", "build", "verify"):
        command = commands.add_parser(action)
        command.add_argument("--strict", action="store_true", help="require clean build inputs")
        command.add_argument("--dockerfile", type=Path, default=DOCKERFILE)
        for repo in ("xian-abci", "xian-contracting"):
            command.add_argument(
                "--" + repo,
                type=Path,
                default=os.getenv(repo.upper().replace("-", "_") + "_DIR", "../" + repo),
            )
        if action != "generate":
            command.add_argument("--image", required=True)
            command.add_argument("--manifest", type=Path, required=action == "verify")
    try:
        run(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
