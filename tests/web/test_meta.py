"""GET /api/version, /api/capabilities, /api/units."""
from __future__ import annotations


def test_list_units_returns_real_engineering_units(web_client):
    r = web_client.get("/api/units")
    assert r.status_code == 200
    units = r.json()["units"]
    assert "degreesFahrenheit" in units
    assert "percent" in units
    assert "noUnits" in units
    assert units == sorted(units)


def test_get_version_returns_the_installed_package_version(web_client):
    from bacpack import bacpack_version

    r = web_client.get("/api/version")
    assert r.status_code == 200
    assert r.json()["version"] == bacpack_version()


def test_get_capabilities_works_with_no_devices_running(web_client):
    from bacpack import bacpack_version

    r = web_client.get("/api/capabilities")
    assert r.status_code == 200
    body = r.json()
    assert body["bacpack_version"] == bacpack_version()
    assert body["bibb_summary"] == {"met": 21, "total": 21}
    assert {s["name"] for s in body["services"]} >= {"who-is", "read-property"}
    assert "trend-log" in body["object_types"]
    assert set(body) == {
        "bacpack_version", "protocol_revision", "segmentation", "max_apdu_length",
        "data_links", "bibb_profile_source", "bibb_summary", "services",
        "object_types", "bibbs",
    }


def test_pics_is_the_conformance_statement_of_the_running_version(web_client):
    from bacpack import bacpack_version
    from bacpack.pics import render_pics

    r = web_client.get("/api/pics")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "<table>" in r.text
    assert f"Product version: {bacpack_version()}" in r.text

    raw = web_client.get("/api/pics.md")
    assert raw.status_code == 200
    # Shown in the browser, not downloaded: text/markdown is saved to disk by most.
    assert raw.headers["content-type"].startswith("text/plain")
    assert raw.headers["content-disposition"].startswith("inline")
    assert raw.text == render_pics()


def test_pics_needs_the_login_like_the_rest_of_the_api(web_client):
    from tests.web._helpers import enable_login, session_cookie

    enable_login(web_client)
    assert web_client.get("/api/pics").status_code == 401
    assert web_client.get("/api/pics.md").status_code == 401
    session_cookie(web_client)
    assert web_client.get("/api/pics").status_code == 200
    assert web_client.get("/api/pics.md").status_code == 200


def test_version_reports_no_update_until_one_is_found(web_client):
    body = web_client.get("/api/version").json()
    assert body["latest_version"] is None
    assert body["release_url"] is None
    assert body["update_check"] is True
    assert {"version", "service", "listen_address"} <= set(body)


def test_version_reports_a_found_release_only_while_the_switch_is_on(web_client):
    checker = web_client.app.state.update_checker
    checker.latest_version = "9.9.9"
    checker.release_url = "https://github.com/dmpatters/BACpack/releases/tag/v9.9.9"
    body = web_client.get("/api/version").json()
    assert body["latest_version"] == "9.9.9"
    assert body["release_url"].endswith("v9.9.9")

    assert web_client.put("/api/settings/network", json={"update_check_enabled": False}).status_code == 200
    body = web_client.get("/api/version").json()
    assert body["update_check"] is False
    assert body["latest_version"] is None
    assert body["release_url"] is None


def test_the_switch_is_read_and_written_with_the_network_settings(web_client):
    assert web_client.get("/api/settings/network").json()["update_check_enabled"] is True
    r = web_client.put("/api/settings/network", json={"update_check_enabled": False})
    assert r.json()["update_check_enabled"] is False
    assert web_client.get("/api/settings/network").json()["update_check_enabled"] is False
    assert web_client.put("/api/settings/network", json={"update_check_enabled": None}).status_code == 422
    assert web_client.put("/api/settings/network", json={"update_check_enabled": "maybe"}).status_code == 422


def test_the_checker_runs_in_the_web_process_and_stops_with_it(web_client):
    assert web_client.app.state.update_checker.running is True


def test_the_checker_is_stopped_at_shutdown(tmp_path, _template_db, monkeypatch):
    from fastapi.testclient import TestClient

    from bacpack.web.app import create_app
    from tests.conftest import _copy_template

    db_path = _copy_template(_template_db, tmp_path / "web-test.db")
    monkeypatch.setattr("bacpack.web.app.init_db", lambda engine: None)
    app = create_app(db_path=str(db_path))
    with TestClient(app, base_url="http://127.0.0.1"):
        checker = app.state.update_checker
        assert checker.running is True
    assert checker.running is False


def test_a_saved_switch_reaches_the_running_checker(web_client, monkeypatch):
    checker = web_client.app.state.update_checker
    woken = []
    monkeypatch.setattr(checker, "poke", lambda: woken.append(True))
    web_client.put("/api/settings/network", json={"update_check_enabled": False})
    assert woken == [True]
    assert checker.enabled is False
    web_client.put("/api/settings/network", json={"trend_soft_limit_mb": 1})
    assert woken == [True]


def test_shutdown_calls_the_checkers_stop(tmp_path, _template_db, monkeypatch):
    from fastapi.testclient import TestClient

    from bacpack.update_check import UpdateChecker
    from bacpack.web.app import create_app
    from tests.conftest import _copy_template

    stopped = []
    real_stop = UpdateChecker.stop

    async def stop(self):
        stopped.append(True)
        await real_stop(self)

    monkeypatch.setattr(UpdateChecker, "stop", stop)
    db_path = _copy_template(_template_db, tmp_path / "web-test.db")
    monkeypatch.setattr("bacpack.web.app.init_db", lambda engine: None)
    with TestClient(create_app(db_path=str(db_path)), base_url="http://127.0.0.1"):
        assert stopped == []
    assert stopped == [True]


def test_version_reports_when_the_last_check_succeeded(web_client):
    import datetime as dt

    from bacpack import timeutil

    checker = web_client.app.state.update_checker
    assert web_client.get("/api/version").json()["update_checked_at"] is None
    checker.checked_at = dt.datetime(2026, 12, 19, 8, 30, 0)
    assert web_client.get("/api/version").json()["update_checked_at"] == timeutil.iso_utc(checker.checked_at)

    assert web_client.put("/api/settings/network", json={"update_check_enabled": False}).status_code == 200
    assert web_client.get("/api/version").json()["update_checked_at"] is None


def test_web_tests_never_reach_the_network_for_the_update_check(web_client, monkeypatch):
    import asyncio

    import httpx

    opened = []
    monkeypatch.setattr(httpx.AsyncClient, "__init__", lambda self, *a, **k: opened.append(True))
    asyncio.run(web_client.app.state.update_checker.check_once())
    assert opened == []
