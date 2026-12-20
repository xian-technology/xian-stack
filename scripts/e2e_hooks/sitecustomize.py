"""Inject a single commit fault into a disposable Malachite application process."""

import importlib
import json
import os
import signal
from pathlib import Path

from contracting.storage.driver import Driver
from xian.xian_abci import Xian

commit_module = importlib.import_module("xian.methods.commit")
arm_path = Path(os.environ["XIAN_E2E_TEST_ARM"])
hit_path = arm_path.with_suffix(".hit.json")
original_commit = Driver.commit
original_mirror = commit_module.try_write_latest_block
candidate = None


def crash(plan):
    # Remove the arm before killing so replay can make progress.
    arm_path.unlink()
    with hit_path.open("w") as stream:
        json.dump({**plan, "pid": os.getpid()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.kill(os.getpid(), signal.SIGKILL)


def commit(self):
    global candidate
    candidate = None
    if arm_path.exists():
        plan = json.loads(arm_path.read_text())
        if dict(self.pending_items()).get(plan["key"]) == plan["value"]:
            candidate = plan
            if plan["stage"] == "before_persist":
                crash(candidate)
    result = original_commit(self)
    if candidate is not None and candidate["stage"] == "after_persist":
        crash(candidate)
    return result


def write_mirror(*args, **kwargs):
    result = original_mirror(*args, **kwargs)
    if candidate is not None and candidate["stage"] == "before_response":
        crash(candidate)
    return result


original_response = Xian.commit_decided_block


async def commit_response(self, request):
    result = await original_response(self, request)
    if candidate is not None and candidate["stage"] == "before_response":
        crash(candidate)
    return result


Xian.commit_decided_block = commit_response


Driver.commit = commit
commit_module.try_write_latest_block = write_mirror
