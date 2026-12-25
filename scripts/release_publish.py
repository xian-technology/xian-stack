"""Tag release units in dependency order and wait until each one is live."""

import time

INTERVAL = 60
# Two hours without any progress. The native wheels take the longest to build.
CHECKS = 120


class PublishError(Exception):
    pass


def _watched(keys, units) -> list[str]:
    """`keys` and their providers. An earlier run can have tagged one that is not live yet."""
    return list(dict.fromkeys(key for name in keys for key in (*units[name].after_units, name)))


def _not_live(keys, live, failed_run) -> list[str]:
    waiting = [key for key in keys if not live(key)]
    failures = [f"{key}: {url}" for key in waiting if (url := failed_run(key))]
    if failures:
        raise PublishError("The release workflow failed for " + ", ".join(failures))
    return waiting


def _tag_ready(pending, waiting, units, tag) -> bool:
    """Tag and drop every pending unit whose providers are live."""
    blocked = {*pending, *waiting}
    ready = [key for key in pending if blocked.isdisjoint(units[key].after_units)]
    for key in ready:
        tag(key)
        pending.remove(key)
    return bool(ready)


def publish(keys, units, *, tag, live, failed_run, sleep=time.sleep) -> None:
    """Tag `keys`, given in release order. Running it again continues where it stopped."""
    pending = list(keys)
    watched = _watched(keys, units)
    shown = None
    checks = CHECKS
    while True:
        try:
            waiting = _not_live([key for key in watched if key not in pending], live, failed_run)
        except (OSError, RuntimeError) as error:
            message = f"Could not check the release, trying again: {error}"
        else:
            if _tag_ready(pending, waiting, units, tag):
                checks = CHECKS
                continue
            if not pending and not waiting:
                return
            message = "Waiting for: " + ", ".join(waiting)
        if message != shown:
            print(message, flush=True)
            shown = message
        if not checks:
            raise PublishError(f"No progress for {CHECKS * INTERVAL // 3600} hours. {message}")
        checks -= 1
        sleep(INTERVAL)
