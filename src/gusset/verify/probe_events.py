"""Pytest plugin for the Linux probe supervisor. Keep events separate from pytest's captured output."""

import ctypes
import faulthandler
import json
import os
import signal
import time
from pathlib import Path


def pytest_configure(config):
    supervisor = int(os.environ.pop("GUSSET_PROBE_SUPERVISOR"))
    prctl = ctypes.CDLL(None).prctl
    # A cancelled terminal can take the supervisor and Xvfb away together.
    # Even a worker stuck inside a GL call must exit if its parent disappears.
    prctl(1, signal.SIGKILL, 0, 0, 0)  # PR_SET_PDEATHSIG
    if os.getppid() != supervisor:
        raise SystemExit("probe supervisor exited during startup")
    # Under Yama scope 1 let the parent's debugger trace this worker, even though
    # the debugger itself is a sibling process. Never allow arbitrary tracers.
    prctl(0x59616D61, supervisor, 0, 0, 0)  # PR_SET_PTRACER
    config.pluginmanager.register(ProbeEvents(config))


class ProbeEvents:
    def __init__(self, config):
        path = Path(os.environ["GUSSET_PROBE_EVENTS"])
        self.events = path.open("w", encoding="utf-8", buffering=1)
        self.stacks = path.with_suffix(".stack").open("w")
        config.add_cleanup(self.events.close)
        config.add_cleanup(self.stacks.close)
        self.limit = float(os.environ["GUSSET_PROBE_LIMIT"])

    def pytest_collection_finish(self, session):
        self.probes = {item.nodeid for item in session.items if "pr_ui" in item.keywords}
        print(json.dumps({"nodes": [item.nodeid for item in session.items]}), file=self.events)

    def pytest_runtest_logstart(self, nodeid, location):
        # Other branch tests keep the repository's longer timeout.
        limit = self.limit if nodeid in self.probes else 600
        # The C watchdog thread can dump Python frames even with the GIL held.
        # Take them just before the parent stops the process for a native stack.
        faulthandler.dump_traceback_later(limit * 0.95, file=self.stacks)
        print(json.dumps({"start": nodeid, "time": time.monotonic(), "limit": limit}), file=self.events)

    def pytest_runtest_logreport(self, report):
        if not report.passed:
            print(json.dumps({"outcome": report.outcome, "message": str(report.longrepr)[-4096:]}), file=self.events)

    def pytest_runtest_logfinish(self, nodeid, location):
        faulthandler.cancel_dump_traceback_later()
        print(json.dumps({"finish": time.monotonic()}), file=self.events)
