"""The pause a fault sequence puts on a point's drivers, and the sequence's own writes."""
from __future__ import annotations

import asyncio

import pytest
from unittest.mock import AsyncMock

from bacpypes3.primitivedata import ObjectIdentifier

from bacpack import fault_cover
from bacpack.bacnet import (
    apply_sequence_value,
    feed_slot_content,
    release_sequence_slot,
    restore_feed_slot,
    write_feed_value,
    write_manual_value,
)
from bacpack.models import BacnetObject, Device
from bacpack.object_builder import build_application, build_bacnet_object


def _av(row_id=7, **fields):
    live = build_bacnet_object(
        BacnetObject(object_type="analog-value", instance_number=1, name="AV-1", relinquish_default="0", **fields)
    )
    live._row_id = row_id
    return live


def _slot_10(live):
    return live.priorityArray[9]


async def test_a_covered_point_swallows_a_feed_write():
    live = _av()
    fault_cover.cover(7)

    assert await write_feed_value(live, 5.0) is True

    assert _slot_10(live).null is not None  # still empty
    assert live.presentValue == 0.0


async def test_the_cover_records_the_latest_value_and_a_relinquish():
    live = _av()
    held = fault_cover.cover(7)
    assert held.last_driver == (False, None)

    await write_feed_value(live, 5.0)
    assert held.last_driver == (True, 5.0)
    await write_feed_value(live, None)
    assert held.last_driver == (True, None)


async def test_uncovered_points_write_as_before():
    live = _av()
    assert await write_feed_value(live, 5.0) is True
    assert live.presentValue == 5.0


async def test_a_point_covered_after_a_write_stops_taking_them():
    live = _av()
    await write_feed_value(live, 5.0)
    fault_cover.cover(7)
    await write_feed_value(live, 9.0)
    assert live.presentValue == 5.0


async def test_cover_is_keyed_by_row_id_so_a_swapped_object_stays_covered():
    old = _av(row_id=7)
    fault_cover.cover(7)
    swapped = _av(row_id=7)

    assert fault_cover.is_covered(old) and fault_cover.is_covered(swapped)
    await write_feed_value(swapped, 5.0)
    assert swapped.presentValue == 0.0


async def test_an_object_with_no_row_id_is_never_covered():
    live = build_bacnet_object(BacnetObject(object_type="analog-value", instance_number=1, name="AV-1"))
    fault_cover.cover(7)
    assert not fault_cover.is_covered(live)
    await write_feed_value(live, 5.0)
    assert live.presentValue == 5.0


async def test_clear_all_lifts_every_cover():
    live = _av()
    fault_cover.cover(7)
    fault_cover.cover(8, "controller")
    fault_cover.clear_all()
    assert fault_cover.get(7) is None and fault_cover.get(8) is None
    await write_feed_value(live, 5.0)
    assert live.presentValue == 5.0


async def test_lifting_a_cover_counts_a_release():
    before = fault_cover.release_count(7)
    fault_cover.cover(7)
    assert fault_cover.release_count(7) == before
    lifted = fault_cover.uncover(7)
    assert lifted is not None and fault_cover.release_count(7) == before + 1
    assert fault_cover.uncover(7) is None and fault_cover.release_count(7) == before + 1


async def test_a_controller_mode_cover_does_not_swallow_a_feed_write():
    live = _av()
    fault_cover.cover(7, "controller")
    await write_feed_value(live, 5.0)
    assert live.presentValue == 5.0


async def test_the_reliability_override_is_read_from_the_cover():
    live = _av()
    assert fault_cover.reliability_override(live) is None
    fault_cover.cover(7, "controller").reliability_override = "over-range"
    assert fault_cover.reliability_override(live) == "over-range"


async def test_the_reliability_override_outlives_the_cover_until_it_is_dropped():
    live = _av()
    fault_cover.cover(7, "controller").reliability_override = "over-range"
    fault_cover.uncover(7)
    assert fault_cover.reliability_override(live) == "over-range"
    fault_cover.hold_reliability(7, None)
    assert fault_cover.reliability_override(live) is None


async def test_manual_writes_are_not_paused():
    live = _av()
    fault_cover.cover(7)
    await write_manual_value(live, 3.0)
    assert live.presentValue == 3.0
    assert live.priorityArray[7].real == 3.0


# --- The sequence's own writes ----------------------------------------------


async def test_apply_sequence_value_sets_slot_10_and_runs_the_alarm():
    app = build_application(
        Device(id=599001, name="D", vendor_identifier=999),
        [
            BacnetObject(object_type="notification-class", instance_number=1, name="NC-1"),
            BacnetObject(
                object_type="analog-value", instance_number=1, name="AV-1", relinquish_default="0",
                alarming_enabled=True, notification_class_instance=1, alarm_high_limit=80.0,
            ),
        ],
    )
    live = app.get_object_id(ObjectIdentifier(("analog-value", 1)))
    await asyncio.sleep(0)

    apply_sequence_value(live, 95.0)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert _slot_10(live).real == 95.0
    assert live.presentValue == 95.0
    assert live.eventState.attr == "highLimit"


async def test_apply_sequence_value_on_an_input_sets_present_value():
    live = build_bacnet_object(
        BacnetObject(object_type="analog-input", instance_number=1, name="AI-1", units="percent")
    )
    apply_sequence_value(live, 12.5)
    assert live.presentValue == 12.5


async def test_apply_sequence_value_is_not_forwarded_on_a_proxy():
    live = _av()
    forward = AsyncMock()
    live._proxy_forward = forward

    apply_sequence_value(live, 4.0)

    forward.assert_not_called()
    assert live.presentValue == 4.0


async def test_apply_sequence_value_casts_to_the_points_type():
    live = build_bacnet_object(
        BacnetObject(
            object_type="binary-value", instance_number=1, name="BV-1", relinquish_default="inactive"
        )
    )
    apply_sequence_value(live, "active")
    assert str(live.presentValue) == "active"
    msv = build_bacnet_object(
        BacnetObject(
            object_type="multi-state-value", instance_number=1, name="MSV-1", state_text=["a", "b", "c"],
            relinquish_default="1",
        )
    )
    apply_sequence_value(msv, 3)
    assert int(msv.presentValue) == 3


async def test_the_slot_is_saved_and_restored():
    live = _av()
    apply_sequence_value(live, 33.0)
    saved = feed_slot_content(live)
    apply_sequence_value(live, 99.0)
    restore_feed_slot(live, saved)
    assert _slot_10(live).real == 33.0 and live.presentValue == 33.0


async def test_an_empty_slot_is_relinquished_on_restore():
    live = _av()
    saved = feed_slot_content(live)
    apply_sequence_value(live, 99.0)
    restore_feed_slot(live, saved)
    assert _slot_10(live).null is not None
    assert live.presentValue == 0.0


async def test_an_input_restores_its_present_value():
    live = build_bacnet_object(
        BacnetObject(object_type="analog-input", instance_number=1, name="AI-1", units="percent", start_value="8")
    )
    saved = feed_slot_content(live)
    apply_sequence_value(live, 70.0)
    restore_feed_slot(live, saved)
    assert live.presentValue == 8.0


async def test_release_sequence_slot_empties_slot_10_only():
    live = _av()
    apply_sequence_value(live, 70.0)
    await write_manual_value(live, 3.0)
    release_sequence_slot(live)
    assert _slot_10(live).null is not None
    assert live.priorityArray[7].real == 3.0
