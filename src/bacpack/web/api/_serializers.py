"""Response-dict builders shared by more than one router module: most
responses are plain dicts built from ORM objects, not models."""
from __future__ import annotations

from typing import Optional

from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from ... import fault_sequence_state, object_config
from ...models import BacnetObject


def _priority_10_schedule_targets(session: Session, device_ids) -> set:
    """(device id, object type, instance) of every local point a Schedule
    writes at priority 10, one query for all the devices."""
    targets = set()
    for schedule in session.scalars(
        select(BacnetObject).where(
            BacnetObject.device_id.in_(set(device_ids)),
            BacnetObject.object_type == "schedule",
            BacnetObject.schedule_priority == 10,
        )
    ):
        for target in schedule.schedule_write_targets or []:
            if target.get("device_instance") is None:
                targets.add((schedule.device_id, target.get("object_type"), target.get("instance_number")))
    return targets


def _has_sequence_state(obj: BacnetObject) -> bool:
    """A saved sequence, or cleanups still owed after it was cleared."""
    return obj.fault_sequence is not None or bool(obj.runtime.fault_cleanup)


def _sequence_proxy(obj: BacnetObject) -> Optional[dict]:
    """The real controller point a proxy mapping reaches, shown even when the
    object has no sequence yet (the status is null then)."""
    mapping = obj.connector_mapping
    if mapping is None or mapping.direction != "proxy":
        return None
    point = None
    if mapping.remote_object_type and mapping.remote_object_instance is not None:
        point = f"{mapping.remote_object_type}:{mapping.remote_object_instance}"
    return {"address": mapping.connector.remote_address, "point": point}


def _sequence_status(obj: BacnetObject, schedule_targets: Optional[set]) -> Optional[dict]:
    if not _has_sequence_state(obj):
        return None
    if schedule_targets is None:
        session = object_session(obj)
        schedule_targets = _priority_10_schedule_targets(session, [obj.device_id]) if session is not None else set()
    return fault_sequence_state.status_dict(
        obj,
        object_config.row_from_object(obj),
        schedules_writing_at_10=(obj.device_id, obj.object_type, obj.instance_number) in schedule_targets,
        has_proxy=obj.connector_mapping is not None and obj.connector_mapping.direction == "proxy",
    )


def objects_response(objects) -> JSONResponse:
    """A device's objects, encoded here: a plain def route calls this in its
    worker thread, while a returned list would be run through
    jsonable_encoder on the event loop (~0.3 s for 5,000 objects). Every
    value object_dict gives is already JSON-native."""
    schedule_targets = None
    if any(_has_sequence_state(o) for o in objects):
        session = object_session(objects[0])
        if session is not None:
            schedule_targets = _priority_10_schedule_targets(session, {o.device_id for o in objects})
    return JSONResponse([object_dict(o, schedule_targets) for o in objects])


def object_dict(obj: BacnetObject, schedule_targets: Optional[set] = None) -> dict:
    """`schedule_targets` is _priority_10_schedule_targets' answer, passed by
    a caller that builds many objects so the query runs once."""
    return {
        "id": obj.id,
        "device_id": obj.device_id,
        "object_type": obj.object_type,
        "instance_number": obj.instance_number,
        "name": obj.name,
        "description": obj.description,
        "units": obj.units,
        "bacnet_writable": obj.bacnet_writable,
        "out_of_service_default": obj.out_of_service_default,
        "relinquish_default": obj.relinquish_default,
        "active_text": obj.active_text,
        "inactive_text": obj.inactive_text,
        "start_value": obj.start_value,
        "state_text": obj.state_text,
        "trended": obj.trended,
        "trend_mode": obj.trend_mode,
        "trend_interval_seconds": obj.trend_interval_seconds,
        "trend_sample_cap": obj.trend_sample_cap,
        "trend_log_instance": obj.trend_log_instance,
        "trend_log_name": obj.trend_log_name,
        "trend_reporting_enabled": obj.trend_reporting_enabled,
        "trend_notification_threshold": obj.trend_notification_threshold,
        "trend_notification_class_instance": obj.trend_notification_class_instance,
        "trend_event_enable": obj.trend_event_enable,
        "trend_notify_type": obj.trend_notify_type,
        "trend_event_detection_enable": obj.trend_event_detection_enable,
        "trend_last_notify_record": obj.trend_state.last_notify_record if obj.trend_state is not None else 0,
        "schedule_value_type": obj.schedule_value_type,
        "schedule_default": obj.schedule_default,
        "weekly_schedule": obj.weekly_schedule,
        "exception_schedule": obj.exception_schedule,
        "schedule_effective_start": obj.schedule_effective_start,
        "schedule_effective_end": obj.schedule_effective_end,
        "schedule_priority": obj.schedule_priority,
        "schedule_write_targets": obj.schedule_write_targets,
        "schedule_write_status": obj.runtime.schedule_write_status,
        "date_list": obj.date_list,
        "alarming_enabled": obj.alarming_enabled,
        "notification_class_instance": obj.notification_class_instance,
        "alarm_time_delay": obj.alarm_time_delay,
        "alarm_time_delay_normal": obj.alarm_time_delay_normal,
        "alarm_notify_type": obj.alarm_notify_type,
        "alarm_event_enable": obj.alarm_event_enable,
        "alarm_high_limit": obj.alarm_high_limit,
        "alarm_low_limit": obj.alarm_low_limit,
        "alarm_deadband": obj.alarm_deadband,
        "alarm_limit_enable": obj.alarm_limit_enable,
        "alarm_value": obj.alarm_value,
        "alarm_values": obj.alarm_values,
        "alarm_event_detection_enable": obj.alarm_event_detection_enable,
        "notification_priority": obj.notification_priority,
        "notification_ack_required": obj.notification_ack_required,
        "notification_recipient_list": obj.notification_recipient_list,
        "simulation": obj.simulation,
        "fault_sequence": obj.fault_sequence,
        "fault_sequence_status": _sequence_status(obj, schedule_targets),
        "fault_sequence_proxy": _sequence_proxy(obj),
        # The connector whose read mapping feeds this object, if any.
        "fed_by_connector_id": obj.connector_mapping.connector_id if obj.connector_mapping else None,
        "fed_by_connector_name": obj.connector_mapping.connector.name if obj.connector_mapping else None,
    }
