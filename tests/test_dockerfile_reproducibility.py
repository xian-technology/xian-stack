from pathlib import Path

PROJECT_ROOT = Path(__file__).absolute().parents[1]


def test_malachite_builder_copies_locked_path_dependencies_before_fetch():
    dockerfile = (PROJECT_ROOT / "docker/xian-node.Dockerfile").read_text()
    stage = dockerfile.split(" AS malachite-builder", 1)[1].split("cargo fetch", 1)[0]
    for folder in ("transport", "patches"):
        assert f"COPY --from=xian-abci malachite-node/{folder} ./{folder}" in stage
