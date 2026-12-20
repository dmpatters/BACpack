"""The loop-gap check itself: it must catch a save made on the event loop,
pass one made off it, and leave room for a VM stall of the size shared CI
runners show (about 0.65 s)."""
import asyncio
import sqlite3

import pytest

from tests import loop_gap
from tests.loop_gap import assert_waited_off_the_loop, run_while_locked


def _write(path: str) -> None:
    connection = sqlite3.connect(path, timeout=30)
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS zz_gap (x)")
        connection.commit()
    finally:
        connection.close()


@pytest.mark.asyncio
async def test_a_save_on_the_loop_fails(session_factory):
    path = session_factory.kw["bind"].url.database

    async def on_loop():
        _write(path)

    run = await run_while_locked(session_factory, on_loop)
    with pytest.raises(AssertionError, match="event loop stalled"):
        assert_waited_off_the_loop(run)


@pytest.mark.asyncio
async def test_a_save_off_the_loop_passes(session_factory):
    path = session_factory.kw["bind"].url.database

    run = await run_while_locked(session_factory, lambda: asyncio.to_thread(_write, path))
    assert_waited_off_the_loop(run)


def test_the_bound_leaves_room_for_a_vm_stall_and_catches_a_save():
    # A save on the loop stalls it for nearly the whole lock.
    assert 0.65 < loop_gap.MAX_GAP_SECONDS < loop_gap.LOCK_SECONDS * 0.9
