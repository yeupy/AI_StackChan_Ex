import asyncio
import json

import app as bridge_app


class _CaptureClient:
    def __init__(self, calls: list, get_payload: dict | None = None, post_payload: dict | None = None):
        self._calls = calls
        self._get_payload = get_payload or {}
        self._post_payload = post_payload or {"applied": True, "current_pan": 162, "current_tilt": 115}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def get(self, url: str, **kwargs):
        self._calls.append(("GET", url, kwargs))
        return _Resp(200, self._get_payload)

    async def post(self, url: str, **kwargs):
        self._calls.append(("POST", url, kwargs))
        return _Resp(200, self._post_payload)


class _Resp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


def test_load_settings_defaults_when_file_missing(settings_file):
    assert not settings_file.exists()
    loaded = bridge_app._load_settings()
    assert loaded == bridge_app.DEFAULT_SETTINGS
    assert loaded is not bridge_app.DEFAULT_SETTINGS


def test_settings_update_persistence_and_reload(client, settings_file):
    r1 = client.post("/api/wake_mode", json={"mode": "motion", "face_idle_timeout_sec": 15})
    assert r1.status_code == 200
    assert r1.json()["mode"] == "motion"
    assert r1.json()["face_idle_timeout_sec"] == 15

    r2 = client.post(
        "/api/tracking_mode",
        json={
            "mode": "face",
            "invert_pan": True,
            "lost_target_search": False,
            "search_lcd_expression": False,
            "lost_search_delay_sec": 12,
            "motion_edge_margin_pct": 25,
            "track_home_timeout_sec": 45,
            "idle_boredom_enabled": False,
            "idle_boredom_move_enabled": False,
            "live_monitor_enabled": False,
        },
    )
    assert r2.status_code == 200
    body = r2.json()
    assert body["mode"] == "face"
    assert body["invert_pan"] is True
    assert body["lost_target_search"] is False
    assert body["search_lcd_expression"] is False
    assert body["lost_search_delay_sec"] == 12.0
    assert body["motion_edge_margin_pct"] == 25
    assert body["track_home_timeout_sec"] == 45.0
    assert body["idle_boredom_enabled"] is False
    assert body["idle_boredom_move_enabled"] is False
    assert body["live_monitor_enabled"] is False

    assert settings_file.exists()
    reloaded = bridge_app._load_settings()
    assert reloaded["lcd_wake_mode"] == "motion"
    assert reloaded["face_idle_timeout_sec"] == 15
    assert reloaded["tracking_mode"] == "face"
    assert reloaded["invert_pan"] is True
    assert reloaded["lost_target_search"] is False
    assert reloaded["search_lcd_expression"] is False
    assert reloaded["lost_search_delay_sec"] == 12.0
    assert reloaded["motion_edge_margin_pct"] == 25
    assert reloaded["track_home_timeout_sec"] == 45.0
    assert reloaded["idle_boredom_enabled"] is False
    assert reloaded["idle_boredom_move_enabled"] is False
    assert reloaded["live_monitor_enabled"] is False

    assert client.get("/api/wake_mode").json()["mode"] == "motion"
    assert client.get("/api/tracking_mode").json()["mode"] == "face"
    health = client.get("/health").json()
    assert health["lcd_wake_mode"] == "motion"
    assert health["tracking_mode"] == "face"


def test_load_settings_corrupted_json_fallback(settings_file):
    settings_file.write_text("{corrupted json", encoding="utf-8")
    assert bridge_app._load_settings() == bridge_app.DEFAULT_SETTINGS

    settings_file.write_text('["not", "an", "object"]', encoding="utf-8")
    assert bridge_app._load_settings() == bridge_app.DEFAULT_SETTINGS


def test_settings_clamping_and_invalid_mode_rejection(client, settings_file):
    settings_file.write_text(
        json.dumps(
            {
                "avatar_face": "invalid_face",
                "lcd_wake_mode": "invalid_wake",
                "face_idle_timeout_sec": 999,
                "tracking_mode": "invalid_track",
                "lost_search_delay_sec": 0,
                "motion_edge_margin_pct": 99,
                "track_home_timeout_sec": 1,
            }
        ),
        encoding="utf-8",
    )
    reloaded = bridge_app._load_settings()
    assert reloaded["avatar_face"] == bridge_app.DEFAULT_SETTINGS["avatar_face"]
    assert reloaded["lcd_wake_mode"] == bridge_app.DEFAULT_SETTINGS["lcd_wake_mode"]
    assert reloaded["tracking_mode"] == bridge_app.DEFAULT_SETTINGS["tracking_mode"]
    assert reloaded["face_idle_timeout_sec"] == 300
    assert reloaded["lost_search_delay_sec"] == 1.0
    assert reloaded["motion_edge_margin_pct"] == 40
    assert reloaded["track_home_timeout_sec"] == 5.0

    assert client.post("/api/wake_mode", json={"mode": "bogus"}).status_code == 400
    assert client.post("/api/tracking_mode", json={"mode": "bogus"}).status_code == 400


def test_save_settings_handles_empty_dirname(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(bridge_app, "SETTINGS_PATH", "bridge_settings.json")
    monkeypatch.setattr(bridge_app, "lcd_wake_mode", "always")
    monkeypatch.setattr(bridge_app, "tracking_mode", "motion")

    bridge_app._save_settings()
    out_file = tmp_path / "bridge_settings.json"
    assert out_file.exists()
    reloaded = bridge_app._load_settings()
    assert reloaded["lcd_wake_mode"] == "always"
    assert reloaded["tracking_mode"] == "motion"


def test_reset_settings_restores_defaults_and_persists(client, settings_file, mocked_http_calls):
    assert client.post("/api/wake_mode", json={"mode": "off", "face_idle_timeout_sec": 99}).status_code == 200
    assert client.post("/api/tracking_mode", json={"mode": "motion", "invert_pan": True, "motion_edge_margin_pct": 35}).status_code == 200
    bridge_app.avatar_face = "cat"

    resp = client.post("/api/settings/reset")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["status"] == "ok"
    assert payload["settings"] == bridge_app.DEFAULT_SETTINGS

    assert bridge_app.avatar_face == bridge_app.DEFAULT_SETTINGS["avatar_face"]
    assert bridge_app.lcd_wake_mode == bridge_app.DEFAULT_SETTINGS["lcd_wake_mode"]
    assert bridge_app.face_idle_timeout_sec == bridge_app.DEFAULT_SETTINGS["face_idle_timeout_sec"]
    assert bridge_app.tracking_mode == bridge_app.DEFAULT_SETTINGS["tracking_mode"]
    assert bridge_app.track_invert_pan == bridge_app.DEFAULT_SETTINGS["invert_pan"]
    assert bridge_app.motion_edge_margin_pct == bridge_app.DEFAULT_SETTINGS["motion_edge_margin_pct"]

    reloaded = bridge_app._load_settings()
    assert reloaded == bridge_app.DEFAULT_SETTINGS

    assert any(
        method == "POST" and url == f"{bridge_app.CORES3_BASE_URL}/api/cctv/face"
        for method, url, _kw in mocked_http_calls
    )


def test_cores3_httpx_helpers_use_env_base_url(settings_file, monkeypatch):
    monkeypatch.setattr(bridge_app, "CORES3_BASE_URL", "http://192.0.2.55:8080")
    calls: list = []
    fake_client = _CaptureClient(
        calls,
        get_payload={
            "basic": {
                "servo": {
                    "center": {"x": 162, "y": 115},
                    "lower_limit": {"x": 0, "y": 0},
                    "upper_limit": {"x": 300, "y": 122},
                }
            }
        },
    )

    async def _run():
        await bridge_app.send_core_event(fake_client, face_detected=True, motion_detected=False, expression="happy")
        home = await bridge_app.fetch_core_home_pos(fake_client)
        ack = await bridge_app.send_core_ptz(fake_client, "auto_track", "relative", 5, -3, 300)
        return home, ack

    home, ack = asyncio.run(_run())
    assert home == (162, 115)
    assert ack["applied"] is True
    assert calls[0][0:2] == ("POST", "http://192.0.2.55:8080/api/cctv/event")
    assert calls[1][0:2] == ("GET", "http://192.0.2.55:8080/config")
    assert calls[2][0:2] == ("POST", "http://192.0.2.55:8080/api/cctv/ptz")


def test_shared_http_client_reuse_and_close(settings_file, mocked_http_calls):
    c1 = bridge_app.get_http_client()
    c2 = bridge_app.get_http_client()
    assert c1 is c2
    assert c1.is_closed is False

    asyncio.run(bridge_app.close_http_client())
    assert c1.is_closed is True

    c3 = bridge_app.get_http_client()
    assert c3 is not c1
    assert c3.is_closed is False
