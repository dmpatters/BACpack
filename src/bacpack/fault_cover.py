"""The pause a running fault sequence puts on a point's normal drivers.

A covered point's simulator, connector feed and /api/feed writes don't reach
Present_Value while the sequence runs; `bacnet.write_feed_value` asks
`intercept` first. What each swallowed write asked for is kept in the cover,
so that when the sequence stops the point gets its driver's current value
back even if that driver only pushes on change.

One registry per process, keyed by the saved row id: a live object swapped
for a rebuilt one (an edited field) is the same row and stays covered.
Imports nothing from BACpack.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple


@dataclass
class Cover:
    # "local": the point's drivers are paused. "controller": the point is a
    # proxy whose mirror keeps running and a sequence writes the real
    # controller (its drivers are not paused here).
    mode: str = "local"
    # (asked, value): the latest write a paused driver asked for. A
    # relinquish is asked with value None.
    last_driver: Tuple[bool, Any] = (False, None)
    # The Reliability the sequence holds on the copy of a controller-mode
    # point, which the proxy mirror must not overwrite with no-fault-detected.
    reliability_override: Optional[str] = None
    # A proxy's mapping went away while a local sequence played: its mirror
    # slots are still on the copy and clear when the cover lifts.
    owes_mirror_clear: bool = False


_covers: Dict[int, Cover] = {}
# Per row id, how many times a cover was lifted: a simulator that notices a
# change writes its current value again, though it hasn't changed.
_release_counts: Dict[int, int] = {}
# A Reliability a controller still holds after its cover was lifted, because
# the cleanup that clears it hasn't landed: the copy keeps showing it.
_lingering: Dict[int, str] = {}


def cover(row_id: int, mode: str = "local") -> Cover:
    existing = _covers.get(row_id)
    if existing is not None:
        existing.mode = mode
        return existing
    created = _covers[row_id] = Cover(mode=mode)
    return created


def uncover(row_id: int) -> Optional[Cover]:
    lifted = _covers.pop(row_id, None)
    if lifted is not None:
        if lifted.reliability_override is not None:
            _lingering[row_id] = lifted.reliability_override
        _release_counts[row_id] = _release_counts.get(row_id, 0) + 1
    return lifted


def get(row_id: int) -> Optional[Cover]:
    return _covers.get(row_id)


def _row_id(obj) -> Optional[int]:
    return getattr(obj, "_row_id", None)


def is_covered(obj) -> bool:
    row_id = _row_id(obj)
    return row_id is not None and row_id in _covers


def pauses_mirror(obj) -> bool:
    """True when a proxy's mirror must leave `obj` alone: a sequence plays on
    it in local mode, so it is the sequence's copy, not the controller's."""
    row_id = _row_id(obj)
    held = _covers.get(row_id) if row_id is not None else None
    return held is not None and held.mode == "local"


def intercept(obj, value) -> bool:
    """True when a driver's write to `obj` is swallowed (the point is covered
    in local mode); the value it asked for is remembered."""
    row_id = _row_id(obj)
    held = _covers.get(row_id) if row_id is not None else None
    if held is None or held.mode != "local":
        return False
    held.last_driver = (True, value)
    return True


def release_count(row_id: int) -> int:
    return _release_counts.get(row_id, 0)


def reliability_override(obj) -> Optional[str]:
    row_id = _row_id(obj)
    return None if row_id is None else held_reliability(row_id)


def held_reliability(row_id: int) -> Optional[str]:
    held = _covers.get(row_id)
    return (held.reliability_override if held is not None else None) or _lingering.get(row_id)


def hold_reliability(row_id: int, name: Optional[str]) -> None:
    """Set (or, with None, drop) the Reliability the copy shows for a controller."""
    held = _covers.get(row_id)
    if held is not None:
        held.reliability_override = name
    if name is None:
        _lingering.pop(row_id, None)
    elif held is None:
        _lingering[row_id] = name


def owe_mirror_clear(obj) -> None:
    row_id = _row_id(obj)
    held = _covers.get(row_id) if row_id is not None else None
    if held is not None:
        held.owes_mirror_clear = True


def mirror_back(obj) -> None:
    """The proxy is live again: its mirror slots are the controller's, so
    there is nothing left to clear when the cover lifts."""
    row_id = _row_id(obj)
    held = _covers.get(row_id) if row_id is not None else None
    if held is not None:
        held.owes_mirror_clear = False


def clear_all() -> None:
    for row_id in list(_covers):
        uncover(row_id)
    _lingering.clear()
