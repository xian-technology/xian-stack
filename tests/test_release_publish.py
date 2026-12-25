"""Release units are tagged one after the other, as soon as what they install is live."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).absolute().parents[1] / "scripts"))

import release_publish

UNITS = {
    "types": SimpleNamespace(after_units=()),
    "sdk": SimpleNamespace(after_units=("types",)),
    "linter": SimpleNamespace(after_units=()),
    "stack": SimpleNamespace(after_units=("sdk", "linter")),
}


class Registry:
    """Packages go live a number of checks after their tag. The stack has no package."""

    def __init__(self, live=(), delay=2, failed=()):
        self.log = []
        self.age = dict.fromkeys(live, delay)
        self.delay = delay
        self.failures = set(failed)
        self.outages = 0
        self.outage = None

    def tag(self, key):
        self.log.append(key)
        self.age[key] = 0

    def live(self, key):
        if self.outages:
            self.outages -= 1
            raise self.outage
        return key == "stack" or (
            key not in self.failures and self.age.get(key, -1000) >= self.delay
        )

    def failed_run(self, key):
        return "https://example.invalid/run/1" if key in self.failures else None

    def sleep(self, _):
        self.log.append("wait")
        self.age = {key: age + 1 for key, age in self.age.items()}

    def publish(self, *keys):
        release_publish.publish(
            keys,
            UNITS,
            tag=self.tag,
            live=self.live,
            failed_run=self.failed_run,
            sleep=self.sleep,
        )


def test_a_unit_is_tagged_only_after_its_packages_are_live():
    registry = Registry()
    registry.publish("types", "sdk", "linter", "stack")
    assert registry.log == ["types", "linter", "wait", "wait", "sdk", "wait", "wait", "stack"]


def test_publishing_ends_when_the_last_package_is_live():
    registry = Registry()
    registry.publish("linter")
    assert registry.log == ["linter", "wait", "wait"]


def test_a_resumed_release_waits_for_a_package_tagged_earlier():
    registry = Registry()
    registry.age["types"] = 0
    registry.publish("sdk")
    assert registry.log == ["wait", "wait", "sdk", "wait", "wait"]


def test_a_live_provider_does_not_delay_its_consumer():
    registry = Registry(live=["types"])
    registry.publish("sdk")
    assert registry.log[0] == "sdk"


def test_a_failed_workflow_stops_before_the_next_tag():
    registry = Registry(failed=["types"])
    with pytest.raises(release_publish.PublishError, match="types: https://example.invalid/run/1"):
        registry.publish("types", "sdk")
    assert registry.log == ["types"]


@pytest.mark.parametrize("error", [OSError("unreachable"), RuntimeError("gh: unreachable")])
def test_a_short_outage_is_not_an_answer(error, capsys):
    registry = Registry(live=["types"])
    registry.outages, registry.outage = 1, error
    registry.publish("sdk")
    assert registry.log == ["wait", "sdk", "wait", "wait"]
    assert "unreachable" in capsys.readouterr().out


def test_progress_restarts_the_time_limit():
    registry = Registry(delay=release_publish.CHECKS)
    registry.publish("types", "sdk")
    assert registry.log.count("wait") == 2 * release_publish.CHECKS


def test_waiting_has_an_end():
    registry = Registry(delay=10_000)
    with pytest.raises(release_publish.PublishError, match="for 2 hours. Waiting for: types"):
        registry.publish("types", "sdk")
    assert registry.log == ["types", *["wait"] * release_publish.CHECKS]


def test_the_release_names_what_it_waits_for_once(capsys):
    Registry().publish("types", "sdk")
    assert capsys.readouterr().out.splitlines() == ["Waiting for: types", "Waiting for: sdk"]
