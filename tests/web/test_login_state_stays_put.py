"""Security state stays on the install where it was set: it is not in a config
export, an import can't change it, and the diagnostics file leaves it out."""
from __future__ import annotations

import json

import pytest

from bacpack.config_connectors import SETTINGS_DEFAULTS, ConfigImportError, parse_settings
from bacpack.models import ApiKey, ServerSettings, WebSession
from tests.web._helpers import LOGIN_PASSWORD, enable_login, session_cookie


def test_settings_defaults_hold_no_login_state():
    assert set(SETTINGS_DEFAULTS) == {"trend_retention_days", "log_retention_days", "trend_soft_limit_mb"}


def test_login_state_is_not_in_a_config_export(web_client):
    enable_login(web_client, "PLANT-owner")
    session_cookie(web_client)
    web_client.post("/api/settings/api-keys", json={"name": "PLANT-keyname", "current_password": LOGIN_PASSWORD})
    response = web_client.get("/api/config/export")
    assert response.status_code == 200, response.text
    assert "devices" in response.json()
    exported = response.text.lower()
    for needle in ("login", "plant-owner", "plant-keyname", "api_key", "session", "bpk_"):
        assert needle not in exported, needle


@pytest.mark.parametrize("key", ["login_mode", "login_username", "login_password_hash", "api_keys"])
def test_config_import_cannot_carry_login_settings(key):
    with pytest.raises(ConfigImportError):
        parse_settings({key: "none"})


def test_importing_a_config_leaves_login_sessions_and_keys_alone(web_client):
    enable_login(web_client)
    session_cookie(web_client)
    web_client.post("/api/settings/api-keys", json={"name": "k", "current_password": LOGIN_PASSWORD})
    r = web_client.post(
        "/api/config/import?dry_run=false",
        files={"file": ("c.json", json.dumps({"version": 1, "devices": []}).encode(), "application/json")},
    )
    assert r.status_code == 200, r.text
    with web_client.app.state.session_factory() as session:
        settings = session.get(ServerSettings, 1)
        assert (settings.login_mode, settings.login_username) == ("login", "admin")
        assert session.query(WebSession).count() == 1
        assert session.query(ApiKey).count() == 1


def test_diagnostics_download_leaves_out_credentials_and_keys(web_client):
    import io
    import zipfile

    from bacpack.models import Device
    from tests.web._helpers import _create_device

    enable_login(web_client, "PLANT-owner")
    session_cookie(web_client)
    key = web_client.post("/api/settings/api-keys", json={"name": "k", "current_password": LOGIN_PASSWORD}).json()["key"]
    _create_device(web_client)
    r = web_client.put("/api/devices/599001", json={"bacnet_password": "PLANT-bacnet-pw"})
    assert r.status_code == 200, r.text
    with web_client.app.state.session_factory() as session:
        stored = [
            session.get(ServerSettings, 1).login_password_hash,
            session.get(Device, 599001).bacnet_password_hash,
            session.query(ApiKey).one().key_hash,
            session.query(WebSession).one().token_hash,
        ]
    to_find = [key, LOGIN_PASSWORD, "PLANT-bacnet-pw"]
    for value in stored:
        assert value
        to_find += [value, *value.split("$")]
    r = web_client.get("/api/diagnostics/download?real_values=true")
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        assert archive.namelist()
        for name in archive.namelist():
            text = archive.read(name).decode()
            for secret in to_find:
                assert secret not in text, (name, secret[:6])
