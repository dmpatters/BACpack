"""Fault sequences through export, import, restore and CSV: a sequence is
copied with the object, and arrives stopped unless the importer agrees."""
from __future__ import annotations

import json

import pytest

from bacpack import fault_sequence_state
from bacpack.config_io import export_device_backup
from bacpack.models import BacnetObject, Device, ObjectRuntime
from tests.web._helpers import _create_device, _create_object

NORMAL = {"loop": False, "start_offset_s": 0, "target": "local", "steps": [{"state": "normal", "seconds": 5}]}
TO_CONTROLLER = {**NORMAL, "target": "controller"}
HIGH_ALARM = {"loop": False, "start_offset_s": 0, "target": "local", "steps": [{"state": "high-alarm", "seconds": 30}]}


def _factory(client):
    return client.app.state.session_factory


def _run_flag(client, object_id, value=True):
    with _factory(client)() as session:
        obj = session.get(BacnetObject, object_id)
        if value:
            fault_sequence_state.start(obj)
        else:
            fault_sequence_state.stop(obj)
        session.commit()


def _running(client, object_id) -> bool:
    with _factory(client)() as session:
        return bool(session.get(ObjectRuntime, object_id).fault_sequence_run)


def _two_sequences(client):
    """AV:1 running and AV:2 stopped, both with a sequence."""
    _create_device(client)
    first = _create_object(client, instance_number=1, name="AV-1", fault_sequence=NORMAL)
    second = _create_object(client, instance_number=2, name="AV-2", fault_sequence=TO_CONTROLLER)
    _run_flag(client, first["id"])
    return first["id"], second["id"]


def _export(client, **query):
    r = client.get("/api/config/export", params=query)
    assert r.status_code == 200, r.text
    return r.json()


# --- export ------------------------------------------------------------------------


def test_export_omits_the_running_list_by_default(web_client):
    _two_sequences(web_client)
    assert "running_sequences" not in _export(web_client)


def test_export_with_the_flag_lists_only_running_sequences(web_client):
    _two_sequences(web_client)
    assert _export(web_client, include_running="true")["running_sequences"] == [
        {"device": 599001, "object_type": "analog-value", "instance_number": 1}
    ]


def test_a_stopped_sequence_is_never_listed(web_client):
    first, _ = _two_sequences(web_client)
    _run_flag(web_client, first, False)
    assert _export(web_client, include_running="true")["running_sequences"] == []


def test_the_device_backup_file_never_holds_the_running_list(web_client):
    _two_sequences(web_client)
    with _factory(web_client)() as session:
        document = json.loads(export_device_backup(session.get(Device, 599001)))
    assert "running_sequences" not in document
    assert [o["fault_sequence"] for o in document["devices"][0]["objects"]] == [NORMAL, TO_CONTROLLER]


def test_objects_still_carry_the_sequence_steps_in_every_export(web_client):
    _two_sequences(web_client)
    for query in ({}, {"include_running": "true"}):
        objects = _export(web_client, **query)["devices"][0]["objects"]
        assert [o["fault_sequence"] for o in objects] == [NORMAL, TO_CONTROLLER]


# --- JSON import: the running list -------------------------------------------------


def _import(client, document, *, dry_run=False, **query):
    return client.post(
        "/api/config/import",
        params={"dry_run": str(dry_run).lower(), **query},
        files={"file": ("config.json", json.dumps(document), "application/json")},
    )


def _av(number, sequence=NORMAL, **extra):
    return {
        "object_type": "analog-value", "instance_number": number, "name": f"AV-{number}",
        "fault_sequence": sequence, **extra,
    }


def _document(objects, running=None, device_id=599001):
    document = {"version": 1, "devices": [{"id": device_id, "name": "Demo Device", "objects": objects}]}
    if running is not None:
        document["running_sequences"] = [
            {"device": device_id, "object_type": "analog-value", "instance_number": n} for n in running
        ]
    return document


def _flags(client, device_id=599001) -> dict:
    with _factory(client)() as session:
        return {
            o.instance_number: bool(o.runtime.fault_sequence_run)
            for o in session.query(BacnetObject).filter_by(device_id=device_id).order_by(BacnetObject.instance_number)
        }


def test_dry_run_counts_the_running_sequences_and_those_sent_to_controllers(web_client):
    objects = [_av(n, TO_CONTROLLER if n <= 3 else NORMAL) for n in range(1, 16)]
    r = _import(web_client, _document(objects, running=range(1, 13)), dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["sequences_in_file"] == {"running": 12, "to_controller": 3}


def test_dry_run_without_the_key_has_no_question(web_client):
    r = _import(web_client, _document([_av(1)]), dry_run=True)
    assert r.status_code == 200, r.text
    assert "sequences_in_file" not in r.json()


def test_import_ticked_starts_exactly_the_listed_sequences(web_client):
    r = _import(web_client, _document([_av(1), _av(2), _av(3)], running=[1, 3]), start_sequences="true")
    assert r.status_code == 200, r.text
    assert _flags(web_client) == {1: True, 2: False, 3: True}
    with _factory(web_client)() as session:
        tokens = {o.instance_number: o.runtime.fault_sequence_start_token for o in session.query(BacnetObject)}
    assert tokens == {1: 1, 2: 0, 3: 1}


def test_import_ticked_starts_a_listed_object_that_already_exists(web_client):
    first, _ = _two_sequences(web_client)
    _run_flag(web_client, first, False)
    document = _export(web_client, include_running="true")
    document["running_sequences"] = [{"device": 599001, "object_type": "analog-value", "instance_number": 2}]
    assert _import(web_client, document, start_sequences="true").status_code == 200
    assert _flags(web_client) == {1: False, 2: True}


def test_import_unticked_leaves_everything_stopped_even_a_previously_running_object(web_client):
    first, _ = _two_sequences(web_client)
    document = _export(web_client, include_running="true")
    assert document["running_sequences"]
    assert _import(web_client, document, start_sequences="false").status_code == 200
    assert _flags(web_client) == {1: False, 2: False}
    with _factory(web_client)() as session:
        assert session.get(ObjectRuntime, first).fault_sequence_status["stopped_reason"] == "stopped"


def test_import_with_no_parameter_starts_nothing(web_client):
    assert _import(web_client, _document([_av(1), _av(2)], running=[1, 2])).status_code == 200
    assert _flags(web_client) == {1: False, 2: False}


def test_a_listed_object_that_is_not_in_the_file_is_a_400(web_client):
    r = _import(web_client, _document([_av(1)], running=[1, 9]), start_sequences="true")
    assert r.status_code == 400, r.text
    assert "running_sequences[1]" in r.json()["detail"]
    r = _import(web_client, {**_document([_av(1)]), "running_sequences": [{"device": 599001}]})
    assert r.status_code == 400, r.text


def test_a_listed_object_without_a_sequence_is_ignored(web_client):
    document = _document([_av(1), _av(2, sequence=None)], running=[1, 2])
    assert _import(web_client, document, dry_run=True).json()["sequences_in_file"]["running"] == 1
    assert _import(web_client, document, start_sequences="true").status_code == 200
    assert _flags(web_client) == {1: True, 2: False}


def test_import_takes_a_sequence_that_does_not_fit_and_lists_it(web_client):
    document = _document([_av(1, HIGH_ALARM)])
    preview = _import(web_client, document, dry_run=True)
    assert preview.status_code == 200, preview.text
    notes = preview.json()["objects"]["599001"]["notes"]
    assert [(n["object_type"], n["instance"], n["name"]) for n in notes] == [("analog-value", 1, "AV-1")]
    assert "runs as a normal step" in notes[0]["note"]

    r = _import(web_client, document, plan_digest=preview.json()["plan_digest"])
    assert r.status_code == 200, r.text
    with _factory(web_client)() as session:
        assert session.query(BacnetObject).one().fault_sequence is not None


def test_import_stores_the_normalized_sequence(web_client):
    assert _import(web_client, _document([_av(1, {"steps": [{"state": "normal", "seconds": 5}]})])).status_code == 200
    with _factory(web_client)() as session:
        assert session.query(BacnetObject).one().fault_sequence == NORMAL


ALARMING = {"alarming_enabled": True, "notification_class_instance": 1, "alarm_high_limit": 100.0, "alarm_time_delay": 0}


def _alarming_point_with_a_stale_sequence(client):
    _create_device(client)
    nc = client.post(
        "/api/devices/599001/objects", json={"object_type": "notification-class", "instance_number": 1, "name": "NC-1"}
    )
    assert nc.status_code == 201, nc.text
    created = _create_object(client, **ALARMING)
    url = f"/api/devices/599001/objects/{created['id']}"
    assert client.put(url, json={"fault_sequence": HIGH_ALARM}).status_code == 200
    r = client.put(url, json={"alarming_enabled": False})
    assert r.status_code == 200, r.text


def test_import_accepts_an_unchanged_sequence_that_no_longer_fits(web_client):
    _alarming_point_with_a_stale_sequence(web_client)
    document = _export(web_client)
    # An older or hand-written file may leave the defaults out.
    for obj in document["devices"][0]["objects"]:
        if obj["fault_sequence"] is not None:
            obj["fault_sequence"] = {"steps": obj["fault_sequence"]["steps"]}
    assert _import(web_client, document).status_code == 200
    with _factory(web_client)() as session:
        saved = session.query(BacnetObject).filter_by(object_type="analog-value").one().fault_sequence
    assert saved == HIGH_ALARM


def test_import_still_refuses_a_malformed_sequence(web_client):
    r = _import(web_client, _document([_av(1, {"steps": [{"state": "bogus", "seconds": 5}]})]))
    assert r.status_code in (400, 409), r.text
    assert "fault_sequence" in r.json()["detail"]


def test_a_sync_that_changes_an_objects_type_arrives_with_the_files_sequence_stopped(web_client):
    _two_sequences(web_client)
    objects = [
        {"object_type": "analog-input", "instance_number": 1, "name": "AV-1", "fault_sequence": NORMAL},
        _av(2),
    ]
    assert _import(web_client, _document(objects)).status_code == 200
    with _factory(web_client)() as session:
        rows = {(o.object_type, o.instance_number): o for o in session.query(BacnetObject)}
    assert set(rows) == {("analog-input", 1), ("analog-value", 2)}
    assert rows[("analog-input", 1)].fault_sequence == NORMAL
    assert not rows[("analog-input", 1)].runtime.fault_sequence_run


# --- CSV import, EDE import and the BACnet restore ---------------------------------


def _csv(client):
    return client.get("/api/devices/599001/objects/export.csv").text


def _import_csv(client, csv_text, *, mode):
    return client.post(
        f"/api/devices/599001/objects/import?mode={mode}",
        files={"file": ("objects.csv", csv_text, "text/csv")},
    )


def test_csv_import_leaves_every_sequence_stopped(web_client):
    _two_sequences(web_client)
    assert _flags(web_client) == {1: True, 2: False}
    assert _import_csv(web_client, _csv(web_client), mode="sync").status_code == 200
    assert _flags(web_client) == {1: False, 2: False}


def test_csv_round_trips_the_steps_as_a_json_cell(web_client):
    _two_sequences(web_client)
    text = _csv(web_client)
    _create_device(web_client, device_id=599002, name="Second Device")
    r = web_client.post("/api/devices/599002/objects/import", files={"file": ("objects.csv", text, "text/csv")})
    assert r.status_code == 200, r.text
    got = [o["fault_sequence"] for o in web_client.get("/api/devices/599002/objects").json()]
    assert got == [NORMAL, TO_CONTROLLER]
    assert _flags(web_client, 599002) == {1: False, 2: False}


def test_a_csv_row_with_a_sequence_that_does_not_fit_is_taken(web_client):
    _create_device(web_client)
    created = _create_object(web_client, fault_sequence=NORMAL)
    text = _csv(web_client).replace("normal", "high-alarm")
    assert _import_csv(web_client, text, mode="sync").status_code == 200
    assert web_client.delete(f"/api/devices/599001/objects/{created['id']}").status_code == 204
    assert _import_csv(web_client, text, mode="merge").status_code == 200


def test_an_ede_import_carries_no_sequence(web_client):
    from tests.ede_fixtures import WIDE, device_row, ede_bytes, ede_row, ede_text

    _create_device(web_client)
    rows = [device_row(1000, "Boiler"), ede_row(type=0, instance=1, name="Temp", unit=62)]
    r = web_client.post(
        "/api/devices/599001/objects/import",
        params={"mode": "merge", "dry_run": "false"},
        files={"file": ("plant.csv", ede_bytes(ede_text(rows, columns=WIDE)), "text/csv")},
    )
    assert r.status_code == 200, r.text
    objects = web_client.get("/api/devices/599001/objects").json()
    assert len(objects) == 1
    assert [o["fault_sequence"] for o in objects] == [None]
    assert [o["fault_sequence_status"] for o in objects] == [None]


def _restore(client, document):
    from bacpack.config_io import apply_device_restore

    with _factory(client)() as session:
        apply_device_restore(session, session.get(Device, 599001), json.dumps(document).encode())
        session.commit()


def _backup_document(client):
    with _factory(client)() as session:
        return json.loads(export_device_backup(session.get(Device, 599001)))


def test_a_bacnet_restore_never_starts_a_sequence(web_client):
    _two_sequences(web_client)
    document = _backup_document(web_client)
    # Ignored whatever it says, a bad entry included.
    document["running_sequences"] = [
        {"device": 599001, "object_type": "analog-value", "instance_number": 2},
        {"device": 1, "object_type": "analog-value", "instance_number": 99},
    ]
    _restore(web_client, document)
    assert _flags(web_client)[2] is False


def test_a_restore_stops_a_running_sequence_on_the_device(web_client):
    first, _ = _two_sequences(web_client)
    _restore(web_client, _backup_document(web_client))
    assert _flags(web_client) == {1: False, 2: False}
    with _factory(web_client)() as session:
        assert session.get(ObjectRuntime, first).fault_sequence_status["stopped_reason"] == "restored"


# --- review regressions ------------------------------------------------------------


def test_a_repeated_running_entry_counts_once(web_client):
    r = _import(web_client, _document([_av(1), _av(2)], running=[1, 1, 1]), dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["sequences_in_file"] == {"running": 1, "to_controller": 0}


def test_a_repeated_running_entry_starts_the_sequence_once(web_client):
    assert _import(web_client, _document([_av(1)], running=[1, 1]), start_sequences="true").status_code == 200
    with _factory(web_client)() as session:
        assert session.query(BacnetObject).one().runtime.fault_sequence_start_token == 1


def test_a_start_landing_between_the_preview_and_the_apply_ends_stopped(web_client):
    """The route plans and applies in one session; another request's Start in
    between must not survive an import that agreed to start nothing."""
    from bacpack.web.api import object_io

    first, _ = _two_sequences(web_client)
    _run_flag(web_client, first, False)
    parsed = object_io._parse_config_upload(json.dumps(_export(web_client)).encode())
    with _factory(web_client)() as session:
        plan = object_io._sync_config_or_409(session, parsed, dry_run=True)
        _run_flag(web_client, first, True)
        assert _flags(web_client)[1] is True
        object_io._apply_config(session, _factory(web_client), parsed, plan, None, False)
    assert _flags(web_client) == {1: False, 2: False}





def test_a_batch_with_a_repeated_id_may_set_a_name(web_client):
    _create_device(web_client)
    created = _create_object(web_client)
    r = web_client.patch(
        "/api/devices/599001/objects/batch",
        json={"object_ids": [created["id"], created["id"]], "patch": {"name": "Renamed"}},
    )
    assert r.status_code == 200, r.text
    assert web_client.get(f"/api/devices/599001/objects/{created['id']}").json()["name"] == "Renamed"


def test_an_ede_sync_keeps_a_saved_sequence_unchecked_and_stops_it(web_client):
    from tests.ede_fixtures import WIDE, device_row, ede_bytes, ede_row, ede_text

    _create_device(web_client)
    created = _create_object(web_client, object_type="analog-input", instance_number=1, name="Temp", fault_sequence=NORMAL)
    _run_flag(web_client, created["id"])
    # The saved sequence no longer fits: the sync doesn't check what it doesn't change.
    with _factory(web_client)() as session:
        session.get(BacnetObject, created["id"]).fault_sequence = HIGH_ALARM
        session.commit()
    rows = [device_row(1000, "Boiler"), ede_row(type=0, instance=1, name="Temp", unit=62)]
    r = web_client.post(
        "/api/devices/599001/objects/import",
        params={"mode": "sync", "dry_run": "false"},
        files={"file": ("plant.csv", ede_bytes(ede_text(rows, columns=WIDE)), "text/csv")},
    )
    assert r.status_code == 200, r.text
    with _factory(web_client)() as session:
        obj = session.get(BacnetObject, created["id"])
        assert obj.fault_sequence == HIGH_ALARM
        assert not obj.runtime.fault_sequence_run
        assert obj.runtime.fault_sequence_status["stopped_reason"] == "stopped"


def test_csv_merge_and_sync_list_a_sequence_that_does_not_fit(web_client):
    _create_device(web_client)
    header = "object_type,instance_number,name,fault_sequence\n"
    cell = json.dumps(HIGH_ALARM).replace('"', '""')
    for mode, number in (("merge", 1), ("sync", 2)):
        text = header + f'analog-value,{number},AV-{number},"{cell}"\n'

        def post(dry_run, **params):
            return web_client.post(
                "/api/devices/599001/objects/import",
                params={"mode": mode, "dry_run": str(dry_run).lower(), **params},
                files={"file": ("objects.csv", text, "text/csv")},
            )

        preview = post(True)
        assert preview.status_code == 200, preview.text
        assert [n["instance"] for n in preview.json()["notes"]] == [number]
        applied = post(False, plan_digest=preview.json()["plan_digest"])
        assert applied.status_code == 200, applied.text


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 10**400, [1], {"a": 1}], ids=str)
def test_a_value_that_is_no_number_or_text_is_refused_wherever_it_arrives(web_client, value):
    sequence = {"steps": [{"state": "value", "value": value, "seconds": 5}]}
    document = _document([_av(1, sequence)])
    for dry_run in (True, False):
        r = _import(web_client, document, dry_run=dry_run)
        assert r.status_code in (400, 409), r.text
        assert "fault_sequence" in r.json()["detail"]

    _create_device(web_client)
    cell = json.dumps(sequence).replace('"', '""')
    text = f'object_type,instance_number,name,units,fault_sequence\nanalog-value,1,AV-1,percent,"{cell}"\n'
    for mode in ("merge", "sync"):
        r = _import_csv(web_client, text, mode=mode)
        assert r.status_code in (400, 409), r.text

    body = {"object_type": "analog-value", "instance_number": 1, "name": "AV-1", "units": "percent",
            "fault_sequence": sequence}
    # Sent as text: the client's own encoder refuses a non-finite number.
    r = web_client.post(
        "/api/devices/599001/objects", content=json.dumps(body), headers={"Content-Type": "application/json"}
    )
    assert r.status_code in (400, 422), r.text
