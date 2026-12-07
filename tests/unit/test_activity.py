"""The activity log behind the Status tab (gusset.activity) and the kernel's events into it."""

import logging
import threading

from gusset.activity import KERNEL, ActivityLog, LogHandler
from gusset.kernel import events
from gusset.kernel.client import console_entry


def test_entries_come_in_order_and_since_returns_only_new_ones():
    log = ActivityLog(maxlen=5)
    for i in range(3):
        log.info("app", f"m{i}")
    assert [e.message for e in log.since(0)] == ["m0", "m1", "m2"]
    assert [e.message for e in log.since(2)] == ["m2"]
    assert log.since(log.seq) == []
    for i in range(3, 10):
        log.add("bogus-level", "app", f"m{i}")
    # the log keeps the last five; a reader that fell behind gets those
    assert [e.message for e in log.since(1)] == ["m5", "m6", "m7", "m8", "m9"]
    assert log.entries()[-1].level == "info"
    log.clear()
    assert log.since(0) == [] and log.seq == 10


def test_many_threads_add_without_losing_an_entry():
    log = ActivityLog(maxlen=100_000)

    def add(n):
        for i in range(2000):
            log.info("t", f"{n}-{i}")

    threads = [threading.Thread(target=add, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    seqs = [e.seq for e in log.entries()]
    assert len(seqs) == 16000 and seqs == sorted(seqs) and len(set(seqs)) == 16000


def test_now_prefers_the_kernel_and_keeps_its_start():
    log = ActivityLog()
    assert log.now() is None
    log.set_now("app", "Building")
    log.set_now("agent:1", "T-1: edit_part bracket")
    assert log.now()[0] == "T-1: edit_part bracket"  # the latest started
    log.set_now(KERNEL, "build demo")
    log.set_now(KERNEL, "build demo › part bracket")
    what, secs = log.now()
    assert what == "build demo › part bracket" and secs >= 0
    log.set_now(KERNEL, None)
    log.set_now("agent:1", "")
    assert log.now()[0] == "Building"


def test_python_log_records_become_entries():
    log = ActivityLog()
    logger = logging.getLogger("gusset.test_activity")
    handler = LogHandler(log)
    logger.addHandler(handler)
    try:
        logger.warning("careful")
        try:
            raise ValueError("boom")
        except ValueError:
            logger.exception("it failed")
        logger.info("not shown: below the handler's level")
    finally:
        logger.removeHandler(handler)
    rows = log.entries()
    assert [(e.level, e.source, e.message) for e in rows] == [("warn", "app", "careful"), ("error", "app", "it failed")]
    assert "ValueError: boom" in rows[1].detail


def test_console_lines_get_a_level_and_a_source():
    assert console_entry("Info    : Meshing 1D...") == ("info", "gmsh", "Meshing 1D...")
    assert console_entry("Warning : 3 ill-shaped tets") == ("warn", "gmsh", "3 ill-shaped tets")
    assert console_entry("Error   : no elements") == ("error", "gmsh", "no elements")
    assert console_entry("*** ERR StepReaderData : bad entity") == ("error", "occt", "*** ERR StepReaderData : bad entity")
    assert console_entry("Warning: shape is not closed")[0:2] == ("warn", "occt")
    assert console_entry("Total number of loaded entities : 42") == ("info", "occt",
                                                                       "Total number of loaded entities : 42")
    assert console_entry("Traceback (most recent call last):")[0] == "error"


def test_events_without_a_worker_do_nothing():
    """Outside the worker (an in-process build) nothing is attached and the calls cost nothing."""
    assert not events.attached()
    with events.step("part x"):
        events.phase("DFM rules")
        events.log("info", "nobody hears this")


def test_events_go_to_the_stream_as_json_lines(tmp_path):
    import io
    import json

    out = io.StringIO()
    events.attach(out)
    try:
        with events.step("build demo"):
            with events.step("part bracket"):
                events.phase("DFM rules")
            events.log("ok", "part bracket built")
    finally:
        events.attach(None)
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    nows = [m["text"] for m in lines if m["event"] == "now"]
    assert nows == ["build demo", "build demo › part bracket", "build demo › part bracket: DFM rules",
                    "build demo", ""]
    logs = [(m["level"], m["message"]) for m in lines if m["event"] == "log"]
    assert logs == [("debug", "DFM rules"), ("ok", "part bracket built")]
