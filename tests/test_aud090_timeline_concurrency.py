"""AUD-090: concurrent Timeline.click writers must not fork the chain."""

from __future__ import annotations

import multiprocessing as mp
import threading
from pathlib import Path

from staticclock.timeline import Timeline

PROCS = 8
THREADS = 4
PER_WRITER = 10


def _proc_worker(path: str, tag: str, barrier) -> None:
    gear = Timeline.load(path)
    barrier.wait()
    for i in range(PER_WRITER):
        gear.click(f"{tag}-{i}")


def _assert_clean(path: Path, expected: int) -> None:
    loaded = Timeline.load(path)
    rows = list(loaded)
    assert len(rows) == expected
    numbers = [t.click for t in rows]
    assert numbers == list(range(1, expected + 1)), numbers
    assert len(set(numbers)) == expected
    result = loaded.verify()
    assert result.ok, result.errors


def test_multiprocess_clicks_do_not_fork(tmp_path: Path) -> None:
    path = tmp_path / "ticks.jsonl"
    Timeline.genesis(path, action="start")
    ctx = mp.get_context("spawn")
    barrier = ctx.Barrier(PROCS)
    procs = [ctx.Process(target=_proc_worker, args=(str(path), f"p{k}", barrier)) for k in range(PROCS)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    _assert_clean(path, 1 + PROCS * PER_WRITER)


def test_multithread_clicks_do_not_fork(tmp_path: Path) -> None:
    path = tmp_path / "ticks.jsonl"
    Timeline.genesis(path, action="start")
    gears = [Timeline.load(path) for _ in range(THREADS * 2)]
    barrier = threading.Barrier(len(gears))

    def run(gear: Timeline, tag: str) -> None:
        barrier.wait()
        for i in range(PER_WRITER):
            gear.click(f"{tag}-{i}")

    threads = [threading.Thread(target=run, args=(g, f"t{k}")) for k, g in enumerate(gears)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    _assert_clean(path, 1 + len(gears) * PER_WRITER)


def test_stale_in_memory_timeline_rereads_tail(tmp_path: Path) -> None:
    path = tmp_path / "ticks.jsonl"
    Timeline.genesis(path, action="start")
    stale = Timeline.load(path)
    other = Timeline.load(path)
    other.click("other-1")
    other.click("other-2")
    tick = stale.click("stale-after")
    assert tick.click == 4
    _assert_clean(path, 4)
    assert len(stale) == 4
