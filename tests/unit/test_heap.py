"""Full garbage collections skip the objects alive once the window is built (app/heap.py), and the stall log
(GUSSET_STALL_LOG) records each long full collection."""

import gc

from gusset.app.heap import freeze_long_lived
from gusset.app.stall import StallLog


class Cycle:
    def __init__(self) -> None:
        self.me = self


def test_frozen_objects_leave_full_collections_and_later_garbage_is_still_collected():
    before = len(gc.get_objects())
    try:
        frozen = freeze_long_lived()
        assert frozen >= before // 2
        assert len(gc.get_objects()) < before // 10  # a full collection now walks only what came later
        for _ in range(100):
            Cycle()  # garbage made after the freeze: reference cycles that only a collection frees
        assert gc.collect() >= 100
    finally:
        gc.unfreeze()
    assert len(gc.get_objects()) >= before // 2


def test_the_stall_log_records_a_long_full_collection(tmp_path):
    log = tmp_path / "stalls.log"
    quiet = StallLog(log, gc_ms=60_000)  # no collection takes a minute
    timed = StallLog(log, gc_ms=0)
    gc.callbacks += [quiet._gc, timed._gc]
    try:
        gc.collect(0)  # a young collection is not a full one
        assert not timed._gc_entries
        Cycle()
        gc.collect()
    finally:
        gc.callbacks.remove(quiet._gc)
        gc.callbacks.remove(timed._gc)
    quiet._flush_gc()
    timed._flush_gc()
    lines = log.read_text().splitlines()
    assert len(lines) == 1, lines
    assert "a full garbage collection took" in lines[0] and "MainThread thread: freed" in lines[0]
    assert "frozen" in lines[0]
