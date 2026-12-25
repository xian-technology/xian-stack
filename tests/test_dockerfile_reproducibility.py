import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).absolute().parents[1]


def test_malachite_builder_copies_locked_path_dependencies_before_fetch():
    dockerfile = (PROJECT_ROOT / "docker/xian-node.Dockerfile").read_text()
    stage = dockerfile.split(" AS malachite-builder", 1)[1].split("cargo fetch", 1)[0]
    for folder in ("transport", "patches"):
        assert f"COPY --from=xian-abci malachite-node/{folder} ./{folder}" in stage


def wheel_builder_stage() -> str:
    dockerfile = (PROJECT_ROOT / "docker/xian-node.Dockerfile").read_text()
    return dockerfile.split(" AS python-wheel-builder", 1)[1].split("\nFROM ", 1)[0]


def test_own_wheels_are_built_with_the_installed_tools_only():
    # An isolated build takes the newest tools from PyPI, so two builds of one release can differ.
    stage = wheel_builder_stage()
    builds = re.findall(r"python -m pip wheel(?:.*\\\n)*.*", stage)
    assert builds
    for build in builds:
        assert build.count("pip wheel") == build.count("--no-build-isolation"), build
        assert build.count("pip wheel") == build.count("--check-build-dependencies"), build


def test_every_build_tool_is_installed_in_a_fixed_version():
    dockerfile = (PROJECT_ROOT / "docker/xian-node.Dockerfile").read_text()
    stage = wheel_builder_stage()
    for tool in ("pip", "packaging", "setuptools", "wheel", "maturin"):
        argument = f"{tool.upper()}_VERSION"
        assert re.search(rf"^ARG {argument}=\d+(\.\d+)+$", dockerfile, re.MULTILINE), tool
        assert f"\nARG {argument}\n" in stage, tool
        assert f'{tool}=="${{{argument}}}"' in stage, tool
