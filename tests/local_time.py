import time

import pytest


def unambiguous(moment: float, localtime=time.localtime, mktime=time.mktime) -> bool:
    """True when the wall time at `moment` names that one instant. mktime
    giving `moment` back is not enough: in the repeated fall-back hour it picks
    the first copy, so that copy passes. The wall time an hour either side
    differs from this one only when the hour is not repeated."""
    wall = localtime(moment)
    if abs(mktime(wall[:8] + (-1,)) - moment) >= 1:
        return False
    return all(localtime(moment + shift)[:6] != wall[:6] for shift in (3600, -3600))


def local_target(seconds: float) -> tuple[time.struct_time, float]:
    """A local wall-clock time about `seconds` from now, and its real distance
    from now.

    A BACnet local time carries no DST flag, so a time inside the hour a
    fall-back repeats can mean either copy of it. When now + seconds
    lands there, the target is now - seconds instead: two DST changes are
    never that close together.
    """
    now = time.time()
    for delta in (seconds, -seconds):
        if unambiguous(now + delta):
            return time.localtime(now + delta), delta
    raise AssertionError(f"no unambiguous local time {seconds} s either side of now")


# East of UTC, west of UTC, southern summer (DST in January), and UTC itself.
ZONES = ["UTC", "Asia/Tokyo", "America/Los_Angeles", "Australia/Sydney"]


@pytest.fixture(params=ZONES)
def host_zone(request, monkeypatch):
    """Run a test in each of several host zones: on a UTC host a conversion
    that sends UTC is otherwise indistinguishable from a right one. Without
    time.tzset only the first zone runs, in the host's own zone."""
    if not hasattr(time, "tzset"):
        if request.param != ZONES[0]:
            pytest.skip("time.tzset is Unix-only; the other zones run on Linux")
        yield None
        return
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield request.param
    monkeypatch.undo()
    time.tzset()
