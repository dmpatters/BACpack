"""A fault sequence through the object API."""
from __future__ import annotations

from bacpack.clone_plan import build_plan
from bacpack.models import Device
from tests.web._helpers import _create_device, _create_object

SEQUENCE = {
    "loop": True, "start_offset_s": 0, "target": "local",
    "steps": [{"state": "normal", "seconds": 5}, {"state": "value", "value": 3.5, "seconds": 5}],
}
HIGH_ALARM = {"steps": [{"state": "high-alarm", "seconds": 30}]}
ALARMING = {"alarming_enabled": True, "notification_class_instance": 1, "alarm_high_limit": 100.0, "alarm_time_delay": 0}


def _device_with_a_notification_class(client):
    _create_device(client)
    r = client.post(
        "/api/devices/599001/objects", json={"object_type": "notification-class", "instance_number": 1, "name": "NC-1"}
    )
    assert r.status_code == 201, r.text


def _url(object_id, device_id=599001):
    return f"/api/devices/{device_id}/objects/{object_id}"


def test_create_with_a_sequence_stores_the_normalized_form(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence={"steps": [{"state": "normal", "seconds": 5}]})
    assert created["fault_sequence"] == {
        "loop": False, "start_offset_s": 0, "target": "local", "steps": [{"state": "normal", "seconds": 5}],
    }
    assert web_client.get(_url(created["id"])).json()["fault_sequence"] == created["fault_sequence"]


def test_a_sequence_is_saved_and_read_back(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    assert created["fault_sequence"] == SEQUENCE

    r = web_client.put(_url(created["id"]), json={"fault_sequence": {"steps": [{"state": "normal", "seconds": 9}]}})
    assert r.status_code == 200, r.text
    assert web_client.get(_url(created["id"])).json()["fault_sequence"] == {
        "loop": False, "start_offset_s": 0, "target": "local", "steps": [{"state": "normal", "seconds": 9}],
    }


def test_a_malformed_sequence_is_refused(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    r = web_client.put(_url(created["id"]), json={"fault_sequence": {"steps": [{"state": "normal", "seconds": 0}]}})
    assert r.status_code == 400, r.text
    assert "seconds" in r.text


def test_put_a_high_alarm_step_without_alarming_is_400(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    r = web_client.put(_url(created["id"]), json={"fault_sequence": HIGH_ALARM})
    assert r.status_code == 400, r.text
    assert r.json()["detail"].startswith("fault_sequence: step 1:")
    assert "alarming" in r.json()["detail"]


def test_create_with_a_misfitting_sequence_is_400(web_client):
    _create_device(web_client)
    r = web_client.post(
        "/api/devices/599001/objects",
        json={"object_type": "analog-value", "instance_number": 1, "name": "AV-1", "fault_sequence": HIGH_ALARM},
    )
    assert r.status_code == 400, r.text
    assert web_client.get("/api/devices/599001/objects").json() == []


def test_put_a_high_alarm_step_with_alarming_in_the_same_request_is_saved(web_client):
    _device_with_a_notification_class(web_client)
    created = _create_object(web_client)
    r = web_client.put(_url(created["id"]), json={"fault_sequence": HIGH_ALARM, **ALARMING})
    assert r.status_code == 200, r.text


def test_put_an_exact_value_of_the_wrong_kind_is_400(web_client):
    _create_device(web_client)
    created = _create_object(web_client, object_type="binary-value", name="BV-1")
    r = web_client.put(_url(created["id"]), json={"fault_sequence": {"steps": [{"state": "value", "value": 7.5, "seconds": 5}]}})
    assert r.status_code == 400, r.text
    assert "binary" in r.json()["detail"]


def test_put_a_sequence_on_a_schedule_is_400(web_client):
    from tests.web._helpers import _create_schedule_object

    _create_device(web_client)
    created = _create_schedule_object(web_client).json()
    r = web_client.put(_url(created["id"]), json={"fault_sequence": {"steps": [{"state": "normal", "seconds": 5}]}})
    assert r.status_code == 400, r.text
    assert "no fault sequence" in r.json()["detail"]


def test_turning_alarming_off_later_is_not_refused(web_client):
    _device_with_a_notification_class(web_client)
    created = _create_object(web_client, fault_sequence=None, **ALARMING)
    assert web_client.put(_url(created["id"]), json={"fault_sequence": HIGH_ALARM}).status_code == 200

    r = web_client.put(_url(created["id"]), json={"alarming_enabled": False})
    assert r.status_code == 200, r.text
    assert web_client.get(_url(created["id"])).json()["fault_sequence"]["steps"] == HIGH_ALARM["steps"]


def test_put_null_clears_the_sequence_and_the_run_flag(web_client):
    from bacpack.models import ObjectRuntime

    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    with web_client.app.state.session_factory() as session:
        runtime = session.get(ObjectRuntime, created["id"])
        runtime.fault_sequence_run = True
        session.commit()

    r = web_client.put(_url(created["id"]), json={"fault_sequence": None})
    assert r.status_code == 200, r.text
    assert r.json()["fault_sequence"] is None
    with web_client.app.state.session_factory() as session:
        assert session.get(ObjectRuntime, created["id"]).fault_sequence_run is False


def test_batch_applies_a_sequence_to_every_object_all_or_nothing(web_client):
    _device_with_a_notification_class(web_client)
    first = _create_object(web_client, instance_number=1, name="AV-1", **ALARMING)
    second = _create_object(web_client, instance_number=2, name="AV-2")
    ids = [first["id"], second["id"]]

    r = web_client.patch("/api/devices/599001/objects/batch", json={"object_ids": ids, "patch": {"fault_sequence": HIGH_ALARM}})
    assert r.status_code == 400, r.text
    assert r.json()["detail"].startswith("AV-2: fault_sequence: step 1:")
    assert web_client.get(_url(first["id"])).json()["fault_sequence"] is None

    r = web_client.patch(
        "/api/devices/599001/objects/batch",
        json={"object_ids": ids, "patch": {"fault_sequence": {"steps": [{"state": "normal", "seconds": 5}]}}},
    )
    assert r.status_code == 200, r.text
    assert all(o["fault_sequence"]["steps"] == [{"state": "normal", "seconds": 5}] for o in r.json())


def test_clone_does_not_carry_a_sequence():
    raw = {
        "device": {
            "instance": 4001, "name": "Boiler Room", "description": "", "location": "",
            "vendor_name": "Acme", "vendor_identifier": 42, "object_list_count": 2,
        },
        "objects": [{
            "object_type": "analog-input", "instance": 1, "missing": [], "error": None,
            "props": {"object-name": "AI", "present-value": 1.0},
        }],
        "read_at": "2026-11-01T12:00:00+00:00",
    }
    plan = build_plan(raw, device_id=599050, device_name="Boiler Room")
    assert plan.objects and all(row.get("fault_sequence") is None for row in plan.objects)


# --- status on the object ----------------------------------------------------------


def _runtime(client, object_id, **fields):
    from bacpack.models import ObjectRuntime

    with client.app.state.session_factory() as session:
        runtime = session.get(ObjectRuntime, object_id)
        for key, value in fields.items():
            setattr(runtime, key, value)
        session.commit()


def _status(client, object_id):
    return client.get(_url(object_id)).json()["fault_sequence_status"]


def test_object_get_carries_the_status(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    assert created["fault_sequence_status"] == {
        "running": False, "dormant": False, "step": None, "step_started_at": None, "step_elapsed_s": None,
        "stopped_reason": None,
        "waiting": None, "last_refused": None, "cleanup_pending": False, "misfits": [], "warnings": [],
        "proxy": False, "proxy_address": None, "proxy_point": None,
    }
    assert _status(web_client, created["id"]) == created["fault_sequence_status"]


def test_status_is_null_without_a_sequence(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    assert created["fault_sequence_status"] is None
    assert web_client.get("/api/devices/599001/objects").json()[0]["fault_sequence_status"] is None


def test_running_flag_and_step_show_after_start(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    _runtime(
        web_client, created["id"], fault_sequence_run=True,
        fault_sequence_status={
            "step": 2, "step_started_at": "2026-11-28T10:00:00Z", "stopped_reason": None,
            "waiting": "out-of-service", "last_refused": None, "cleanup_pending": False,
        },
    )
    status = _status(web_client, created["id"])
    assert status["running"] is True and status["step"] == 2 and status["waiting"] == "out-of-service"
    assert status["step_started_at"] == "2026-11-28T10:00:00Z"


def _playing(web_client, started_ago, object_id=None, **status):
    from bacpack import timeutil

    if object_id is None:
        object_id = _create_object(web_client, fault_sequence=SEQUENCE)["id"]
    _runtime(
        web_client, object_id, fault_sequence_run=True,
        fault_sequence_status={
            "step": 2, "step_started_at": "2026-11-28T10:00:00Z", "step_started_host": timeutil.host_seconds() - started_ago,
            "stopped_reason": None, "waiting": None, "last_refused": None, "cleanup_pending": False, **status,
        },
    )
    return object_id


def test_step_elapsed_counts_from_the_host_time_stamp(web_client):
    _create_device(web_client)
    object_id = _playing(web_client, 12.0)
    elapsed = _status(web_client, object_id)["step_elapsed_s"]
    assert 12.0 <= elapsed < 20.0


def test_step_elapsed_ignores_the_device_clock(web_client):
    _create_device(web_client)
    object_id = _playing(web_client, 12.0)
    with web_client.app.state.session_factory() as session:
        session.get(Device, 599001).clock_offset_seconds = 3600.0
        session.commit()
    # step_started_at is device time: nothing here reads it
    elapsed = _status(web_client, object_id)["step_elapsed_s"]
    assert 12.0 <= elapsed < 20.0


def test_step_elapsed_is_null_without_a_playing_step(web_client):
    _create_device(web_client)
    object_id = _playing(web_client, 12.0, step=None)
    assert _status(web_client, object_id)["step_elapsed_s"] is None
    _playing(web_client, 12.0, object_id, step_started_host=None)
    assert _status(web_client, object_id)["step_elapsed_s"] is None
    _playing(web_client, 12.0, object_id)
    assert _status(web_client, object_id)["step_elapsed_s"] is not None
    _runtime(web_client, object_id, fault_sequence_run=False)
    assert _status(web_client, object_id)["step_elapsed_s"] is None


def test_cleanup_pending_comes_from_the_saved_column(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    _runtime(web_client, created["id"], fault_cleanup=[{"kind": "reliability"}])
    assert _status(web_client, created["id"])["cleanup_pending"] is True
    _runtime(web_client, created["id"], fault_sequence_run=True)
    assert _status(web_client, created["id"])["cleanup_pending"] is False  # armed, not owed


def test_config_import_preview_counts_the_owed_cleanups_it_drops(web_client):
    import json

    owed = [{"kind": "reliability"}]
    _create_device(web_client, device_id=599001, name="Keep")
    kept = _create_object(web_client, device_id=599001, instance_number=1, name="AV-1", fault_sequence=SEQUENCE)
    dropped = _create_object(web_client, device_id=599001, instance_number=2, name="AV-2", fault_sequence=SEQUENCE)
    armed = _create_object(web_client, device_id=599001, instance_number=3, name="AV-3", fault_sequence=SEQUENCE)
    _create_device(web_client, device_id=599002, name="Drop")
    on_dropped_device = _create_object(web_client, device_id=599002, instance_number=1, name="AV-1", fault_sequence=SEQUENCE)
    for created in (kept, dropped, on_dropped_device):
        _runtime(web_client, created["id"], fault_cleanup=owed)
    # A running sequence's saved cleanups are armed, not owed.
    _runtime(web_client, armed["id"], fault_cleanup=owed, fault_sequence_run=True)

    doc = {
        "version": 1,
        "devices": [
            {"id": 599001, "name": "Keep", "objects": [
                {"object_type": "analog-value", "instance_number": 1, "name": "AV-1"},
            ]},
        ],
    }
    r = web_client.post("/api/config/import", files={"file": ("config.json", json.dumps(doc), "application/json")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["devices_deleted"] == [599002]
    assert sorted(body["objects"]["599001"]["deleted"]) == ["analog-value:2", "analog-value:3"]
    assert body["cleanups_owed"] == 2

    doc["devices"][0]["objects"] += [
        {"object_type": "analog-value", "instance_number": 2, "name": "AV-2"},
        {"object_type": "analog-value", "instance_number": 3, "name": "AV-3"},
    ]
    doc["devices"].append({"id": 599002, "name": "Drop", "objects": [
        {"object_type": "analog-value", "instance_number": 1, "name": "AV-1"},
    ]})
    r = web_client.post("/api/config/import", files={"file": ("config.json", json.dumps(doc), "application/json")})
    assert r.status_code == 200, r.text
    assert r.json()["cleanups_owed"] == 0


def test_status_names_a_misfit(web_client):
    _device_with_a_notification_class(web_client)
    created = _create_object(web_client, **{**ALARMING, "alarm_time_delay": 10})
    r = web_client.put(_url(created["id"]), json={"fault_sequence": {"steps": [{"state": "high-alarm", "seconds": 5}]}})
    assert r.status_code == 200, r.text
    misfits = r.json()["fault_sequence_status"]["misfits"]
    assert len(misfits) == 1 and misfits[0].startswith("step 1:") and "time delay" in misfits[0]


def test_a_schedule_writing_at_priority_10_adds_a_warning(web_client):
    from tests.web._helpers import _create_schedule_object

    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    target = {"object_type": "analog-value", "instance_number": 1, "property_identifier": "presentValue"}
    r = _create_schedule_object(web_client, schedule_priority=10, schedule_write_targets=[target])
    assert r.status_code == 201, r.text
    warnings = _status(web_client, created["id"])["warnings"]
    assert warnings == ["a Schedule writes this point at priority 10 and a step overwrites it"]


def test_a_schedule_at_another_priority_adds_no_warning(web_client):
    from tests.web._helpers import _create_schedule_object

    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    target = {"object_type": "analog-value", "instance_number": 1, "property_identifier": "presentValue"}
    assert _create_schedule_object(web_client, schedule_priority=12, schedule_write_targets=[target]).status_code == 201
    assert _status(web_client, created["id"])["warnings"] == []


def test_dormant_reports_after_a_retype(web_client):
    from bacpack.models import BacnetObject

    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    _runtime(web_client, created["id"], fault_sequence_run=True)
    with web_client.app.state.session_factory() as session:
        session.get(BacnetObject, created["id"]).object_type = "calendar"
        session.commit()
    status = _status(web_client, created["id"])
    assert status["dormant"] is True and status["running"] is False
    assert web_client.get(_url(created["id"])).json()["fault_sequence"]["steps"] == SEQUENCE["steps"]


def test_the_objects_list_runs_one_schedule_query(web_client):
    from sqlalchemy import event

    _create_device(web_client)
    for number in range(1, 21):
        _create_object(web_client, instance_number=number, name=f"AV-{number}", fault_sequence=SEQUENCE)
    engine = web_client.app.state.session_factory.kw["bind"]
    seen = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "schedule" in str(parameters):
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert len(web_client.get("/api/devices/599001/objects").json()) == 20
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(seen) == 1


REFUSED = {"at": "2026-11-28T10:00:00Z", "step": 1, "what": "write", "error": "refused"}


def _owed_cleanup_object(client):
    _create_device(client)
    created = _create_object(client, fault_sequence=SEQUENCE)
    _runtime(
        client, created["id"], fault_cleanup=[{"kind": "reliability"}],
        fault_sequence_status={
            "step": 2, "step_started_at": None, "stopped_reason": None, "waiting": None,
            "last_refused": REFUSED, "cleanup_pending": True,
        },
    )
    return created["id"]


def _assert_owed_shows(client, object_id):
    status = _status(client, object_id)
    assert status is not None
    assert status["cleanup_pending"] is True and status["last_refused"] == REFUSED
    assert status["running"] is False and status["dormant"] is False and status["misfits"] == []
    assert status["step"] is None


def test_an_owed_cleanup_still_shows_after_the_sequence_is_cleared(web_client):
    object_id = _owed_cleanup_object(web_client)
    r = web_client.put(_url(object_id), json={"fault_sequence": None})
    assert r.status_code == 200, r.text
    assert r.json()["fault_sequence"] is None
    _assert_owed_shows(web_client, object_id)


def test_a_batch_clear_keeps_the_owed_cleanup_and_refusal(web_client):
    object_id = _owed_cleanup_object(web_client)
    r = web_client.patch(
        "/api/devices/599001/objects/batch", json={"object_ids": [object_id], "patch": {"fault_sequence": None}}
    )
    assert r.status_code == 200, r.text
    _assert_owed_shows(web_client, object_id)


# --- start and stop ----------------------------------------------------------------


def _start(client, object_id, device_id=599001):
    return client.post(f"{_url(object_id, device_id)}/fault-sequence/start")


def _stop(client, object_id, device_id=599001):
    return client.post(f"{_url(object_id, device_id)}/fault-sequence/stop")


def _saved_runtime(client, object_id):
    from bacpack.models import ObjectRuntime

    with client.app.state.session_factory() as session:
        runtime = session.get(ObjectRuntime, object_id)
        return runtime.fault_sequence_run, runtime.fault_sequence_start_token


def test_start_sets_the_flag_and_returns_the_object(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    r = _start(web_client, created["id"])
    assert r.status_code == 200, r.text
    assert r.json()["id"] == created["id"] and r.json()["fault_sequence_status"]["running"] is True
    assert _saved_runtime(web_client, created["id"])[0] is True


def test_start_twice_gives_a_new_token(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    _start(web_client, created["id"])
    first = _saved_runtime(web_client, created["id"])[1]
    assert _start(web_client, created["id"]).status_code == 200
    assert _saved_runtime(web_client, created["id"])[1] == first + 1


def test_start_without_a_sequence_is_409(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    r = _start(web_client, created["id"])
    assert r.status_code == 409 and r.json()["detail"] == "no sequence saved"
    assert _saved_runtime(web_client, created["id"])[0] is False


def test_start_on_a_dormant_sequence_is_409(web_client):
    from bacpack.models import BacnetObject

    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    with web_client.app.state.session_factory() as session:
        session.get(BacnetObject, created["id"]).object_type = "calendar"
        session.commit()
    r = _start(web_client, created["id"])
    assert r.status_code == 409 and r.json()["detail"] == "this object's type takes no sequence"


def test_stop_clears_the_flag_and_is_idempotent(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    _start(web_client, created["id"])
    r = _stop(web_client, created["id"])
    assert r.status_code == 200, r.text
    status = r.json()["fault_sequence_status"]
    assert status["running"] is False and status["stopped_reason"] == "stopped"
    _runtime(web_client, created["id"], fault_sequence_status={**status, "stopped_reason": "ended"})
    again = _stop(web_client, created["id"])
    assert again.status_code == 200 and again.json()["fault_sequence_status"]["stopped_reason"] == "ended"


def test_routes_404_for_a_missing_object_or_device(web_client):
    _create_device(web_client)
    assert _start(web_client, 999).status_code == 404
    assert _stop(web_client, 999).status_code == 404
    assert _start(web_client, 1, device_id=424242).status_code == 404


def test_start_works_while_the_device_is_stopped(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    with web_client.app.state.session_factory() as session:
        assert session.get(Device, 599001).runtime.process_status == "stopped"
    r = _start(web_client, created["id"])
    assert r.status_code == 200 and r.json()["fault_sequence_status"]["running"] is True


def test_routes_need_login_like_the_others(web_client):
    from tests.web._helpers import enable_login, make_key

    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=SEQUENCE)
    enable_login(web_client)
    key = make_key(web_client)
    assert _start(web_client, created["id"]).status_code == 401
    assert _stop(web_client, created["id"]).status_code == 401
    r = web_client.post(f"{_url(created['id'])}/fault-sequence/start", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 200, r.text


def test_openapi_lists_both_routes(web_client):
    paths = web_client.get("/openapi.json").json()["paths"]
    base = "/api/devices/{device_id}/objects/{object_id}/fault-sequence"
    assert "post" in paths[f"{base}/start"] and "post" in paths[f"{base}/stop"]


# --- batch stagger -----------------------------------------------------------------

NORMAL = {"steps": [{"state": "normal", "seconds": 5}]}


def _three_objects(client):
    _create_device(client)
    return [_create_object(client, instance_number=n, name=f"AV-{n}")["id"] for n in (1, 2, 3)]


def _batch(client, ids, sequence, **extra):
    return client.patch(
        "/api/devices/599001/objects/batch", json={"object_ids": ids, "patch": {"fault_sequence": sequence}, **extra}
    )


def _offsets(client, ids):
    return [client.get(_url(i)).json()["fault_sequence"]["start_offset_s"] for i in ids]


def test_even_stagger_spreads_offsets(web_client):
    ids = _three_objects(web_client)
    assert _batch(web_client, ids, NORMAL, stagger_s=10).status_code == 200
    assert _offsets(web_client, ids) == [0, 10, 20]


def test_even_stagger_adds_the_patchs_own_offset(web_client):
    ids = _three_objects(web_client)
    assert _batch(web_client, ids, {**NORMAL, "start_offset_s": 5}, stagger_s=10).status_code == 200
    assert _offsets(web_client, ids) == [5, 15, 25]


def test_without_a_stagger_the_patchs_offset_goes_to_all(web_client):
    ids = _three_objects(web_client)
    assert _batch(web_client, ids, {**NORMAL, "start_offset_s": 7}).status_code == 200
    assert _offsets(web_client, ids) == [7, 7, 7]


def test_random_stagger_stays_inside_the_window(web_client, monkeypatch):
    import random

    from bacpack.web.api import objects_batch

    monkeypatch.setattr(objects_batch, "_random", random.Random(4))
    ids = _three_objects(web_client)
    assert _batch(web_client, ids, {**NORMAL, "start_offset_s": 100}, stagger_s=30, stagger_mode="random").status_code == 200
    offsets = _offsets(web_client, ids)
    assert all(100 <= offset <= 130 for offset in offsets) and len(set(offsets)) > 1
    expected = random.Random(4)
    assert offsets == [100 + expected.randint(0, 30) for _ in ids]


def test_stagger_over_the_limit_is_400_and_changes_nothing(web_client):
    ids = _three_objects(web_client)
    r = _batch(web_client, ids, NORMAL, stagger_s=50000)
    assert r.status_code == 400, r.text
    assert r.json()["detail"].startswith("AV-3: ")
    assert [web_client.get(_url(i)).json()["fault_sequence"] for i in ids] == [None, None, None]


def test_stagger_without_a_sequence_is_ignored(web_client):
    ids = _three_objects(web_client)
    r = web_client.patch(
        "/api/devices/599001/objects/batch",
        json={"object_ids": ids, "patch": {"description": "x"}, "stagger_s": 10},
    )
    assert r.status_code == 200, r.text
    assert [o["fault_sequence"] for o in r.json()] == [None, None, None]


def test_a_malformed_sequence_in_a_staggered_batch_is_400(web_client):
    ids = _three_objects(web_client)
    for steps in (5, [5]):
        r = _batch(web_client, ids, {"steps": steps}, stagger_s=10)
        assert r.status_code == 400, r.text


def test_a_stagger_past_the_limit_names_the_offset(web_client):
    ids = _three_objects(web_client)
    r = _batch(web_client, ids, {**NORMAL, "start_offset_s": 86390}, stagger_s=10)
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "AV-3: fault_sequence: the stagger puts start_offset_s at 86410, over 86400"


def test_a_batch_dedupes_ids_before_the_stagger(web_client):
    ids = _three_objects(web_client)
    assert _batch(web_client, [ids[0], ids[0], ids[1]], NORMAL, stagger_s=10).status_code == 200
    assert _offsets(web_client, ids[:2]) == [0, 10]


def test_a_batch_leaves_an_unchanged_sequence_unchecked(web_client):
    _device_with_a_notification_class(web_client)
    created = _create_object(web_client, **ALARMING)
    assert web_client.put(_url(created["id"]), json={"fault_sequence": HIGH_ALARM}).status_code == 200
    assert web_client.put(_url(created["id"]), json={"alarming_enabled": False}).status_code == 200
    same = web_client.get(_url(created["id"])).json()["fault_sequence"]
    assert _batch(web_client, [created["id"]], same).status_code == 200
    r = _batch(web_client, [created["id"]], {"steps": [{"state": "high-alarm", "seconds": 31}]})
    assert r.status_code == 400, r.text


def test_a_put_of_an_unchanged_sequence_is_not_checked_again(web_client):
    _device_with_a_notification_class(web_client)
    created = _create_object(web_client, **ALARMING)
    assert web_client.put(_url(created["id"]), json={"fault_sequence": HIGH_ALARM}).status_code == 200
    assert web_client.put(_url(created["id"]), json={"alarming_enabled": False}).status_code == 200
    # Same sequence, written with its defaults omitted: still the same sequence.
    assert web_client.put(_url(created["id"]), json={"fault_sequence": HIGH_ALARM}).status_code == 200
    r = web_client.put(_url(created["id"]), json={"fault_sequence": {"steps": [{"state": "high-alarm", "seconds": 31}]}})
    assert r.status_code == 400, r.text


def test_a_batch_can_clear_sequences(web_client):
    ids = _three_objects(web_client)
    assert _batch(web_client, ids, NORMAL, stagger_s=1).status_code == 200
    _runtime(web_client, ids[0], fault_sequence_run=True)
    r = _batch(web_client, ids, None, stagger_s=10)
    assert r.status_code == 200, r.text
    assert [o["fault_sequence"] for o in r.json()] == [None, None, None]
    assert _saved_runtime(web_client, ids[0])[0] is False


def _map_proxy(client, object_id, direction="proxy"):
    from bacpack.models import Connector, ConnectorMapping

    with client.app.state.session_factory() as session:
        connector = Connector(
            name="Remote", type="bacnet", url="", device_id=599001, remote_device_instance=2,
            poll_interval_seconds=60, timeout_seconds=1, remote_address="10.0.0.2",
        )
        session.add(connector)
        session.flush()
        session.add(
            ConnectorMapping(
                connector=connector, object_id=object_id, remote_object_type="analog-value",
                remote_object_instance=5, remote_property="present-value", direction=direction,
            )
        )
        session.commit()


def test_a_proxy_point_without_a_sequence_still_names_its_proxy(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    assert created["fault_sequence_proxy"] is None
    _map_proxy(web_client, created["id"])
    got = web_client.get(_url(created["id"])).json()
    assert got["fault_sequence"] is None
    assert got["fault_sequence_status"] is None
    assert got["fault_sequence_proxy"] == {"address": "10.0.0.2", "point": "analog-value:5"}


def test_a_read_mapping_is_not_a_proxy(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    _map_proxy(web_client, created["id"], direction="read")
    assert web_client.get(_url(created["id"])).json()["fault_sequence_proxy"] is None
