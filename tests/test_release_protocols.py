"""Release builds implement exactly the released protocols, never a test protocol."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import release_protocols as protocols


def test_the_release_vm_core_has_no_test_protocol():
    import xian_vm_core

    assert protocols.check_runtime_info(xian_vm_core.runtime_info()) == [1]


@pytest.mark.parametrize(
    ("info", "error"),
    [
        ({"supported_protocols": [1, 2], "test_protocols": [2]}, "test protocols [2]"),
        ({"supported_protocols": [1, 2], "test_protocols": []}, "supports protocols [1, 2]"),
        ({"supported_protocols": [], "test_protocols": []}, "supports protocols []"),
    ],
)
def test_other_python_builds_are_refused(info, error):
    with pytest.raises(ValueError, match=error.replace("[", r"\[").replace("]", r"\]")):
        protocols.check_runtime_info(info)


@pytest.mark.parametrize(
    "text",
    [
        "xian-replay 0.12.1\nsupported_protocols: [1]\ntest_protocols: []\n",
        "xian-replay 0.12.1 supported_protocols: [1]",
        '{"version":"0.12.1","supported_protocols":[1],"test_protocols":[]}',
    ],
)
def test_a_release_native_binary_is_accepted(text):
    assert protocols.check_native_version(text) == [1]


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("xian-replay 0.12.1\n", "does not list supported_protocols"),
        ("supported_protocols: [1, 2]\ntest_protocols: [2]\n", "test protocols [2]"),
        ('{"supported_protocols":[1,2]}', "supports protocols [1, 2]"),
        ("supported_protocols: [1]\nsupported_protocols: [1, 2]\n", "more than once"),
    ],
)
def test_other_native_builds_are_refused(text, error):
    with pytest.raises(ValueError, match=error.replace("[", r"\[").replace("]", r"\]")):
        protocols.check_native_version(text)


def test_the_command_line_checks_a_native_version_text(tmp_path, capsys):
    good = tmp_path / "good"
    good.write_text("supported_protocols: [1]\n")
    assert protocols.main(["native", str(good)]) == 0
    bad = tmp_path / "bad"
    bad.write_text("supported_protocols: [1, 2]\ntest_protocols: [2]\n")
    assert protocols.main(["native", str(bad)]) == 1
    assert "test protocols [2]" in capsys.readouterr().err


def test_the_command_line_checks_the_installed_vm_core():
    assert protocols.main(["python"]) == 0
