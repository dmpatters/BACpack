"""tests/local_time.py's ambiguity check, on a zone that falls back."""
from __future__ import annotations

import calendar
import time

from tests.local_time import unambiguous

# America/Los_Angeles on 2026-11-01: at 09:00 UTC the clocks go from 02:00 PDT
# back to 01:00 PST, so wall times 01:00-02:00 happen twice.
FALL_BACK = calendar.timegm((2026, 11, 1, 9, 0, 0))


def _offset(moment: float) -> int:
    return -7 * 3600 if moment < FALL_BACK else -8 * 3600


def _localtime(moment: float) -> time.struct_time:
    return time.gmtime(moment + _offset(moment))


def _mktime(wall) -> float:
    """The first instant showing this wall time, as the C library picks."""
    base = calendar.timegm(tuple(wall[:6]))
    for offset in (-7 * 3600, -8 * 3600):
        if _offset(base - offset) == offset:
            return float(base - offset)
    raise AssertionError("a wall time in the spring-forward gap")


def _check(moment: float) -> bool:
    return unambiguous(moment, _localtime, _mktime)


def test_a_time_well_outside_the_repeated_hour_is_unambiguous():
    assert _check(FALL_BACK - 6 * 3600)
    assert _check(FALL_BACK + 6 * 3600)


def test_both_copies_of_the_repeated_hour_are_ambiguous():
    first_copy = FALL_BACK - 1800  # 01:30 PDT
    second_copy = FALL_BACK + 1800  # 01:30 PST
    assert _mktime(_localtime(first_copy)) == first_copy  # mktime alone would accept it
    assert not _check(first_copy)
    assert not _check(second_copy)


def test_the_edges_of_the_repeated_hour_are_ambiguous_and_the_hour_after_it_is_not():
    assert not _check(FALL_BACK - 3600 + 60)  # 01:01 PDT, repeated at 01:01 PST
    assert not _check(FALL_BACK + 3600 - 60)  # 01:59 PST
    assert _check(FALL_BACK + 3600 + 60)  # 02:01 PST


def test_the_real_clock_gives_an_unambiguous_target():
    from tests.local_time import local_target

    target, delta = local_target(120)
    assert abs(delta) == 120
    assert target.tm_year >= 2026
