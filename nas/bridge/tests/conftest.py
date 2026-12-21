import os
import sys
import types
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

# Avoid pointing unit tests at any real LAN IP during module import.
os.environ.setdefault("CORES3_IP", "192.0.2.12")
os.environ.setdefault("CORES3_HTTP_PORT", "80")
os.environ.setdefault("NAS_IP", "192.0.2.10")

try:
    import cv2  # noqa: F401

    HAS_REAL_CV2 = True
except Exception:
    HAS_REAL_CV2 = False
    _stub = types.ModuleType("cv2")
    _stub.__is_stub__ = True
    _stub.data = types.SimpleNamespace(haarcascades="")

    class _DummyCascade:
        def __init__(self, *_a, **_kw):
            pass

        def detectMultiScale(self, *_a, **_kw):
            return []

    _stub.CascadeClassifier = _DummyCascade
    sys.modules["cv2"] = _stub

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import app as bridge_app  # noqa: E402


class _FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"applied": True, "ok": True}
        self.text = text

    def json(self) -> dict:
        return self._payload


class _FakeAsyncClient:
    def __init__(self, calls: list, get_payload: dict | None = None, post_payload: dict | None = None):
        self._calls = calls
        self._get_payload = get_payload
        self._post_payload = post_payload
        self.is_closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def aclose(self):
        self.is_closed = True

    async def get(self, url: str, **kwargs):
        self._calls.append(("GET", url, kwargs))
        return _FakeResponse(200, self._get_payload)

    async def post(self, url: str, **kwargs):
        self._calls.append(("POST", url, kwargs))
        return _FakeResponse(200, self._post_payload)


def _restore_default_globals(monkeypatch):
    defaults = bridge_app.DEFAULT_SETTINGS
    monkeypatch.setattr(bridge_app, "avatar_face", defaults["avatar_face"])
    monkeypatch.setattr(bridge_app, "lcd_wake_mode", defaults["lcd_wake_mode"])
    monkeypatch.setattr(bridge_app, "face_idle_timeout_sec", defaults["face_idle_timeout_sec"])
    monkeypatch.setattr(bridge_app, "tracking_mode", defaults["tracking_mode"])
    monkeypatch.setattr(bridge_app, "track_invert_pan", defaults["invert_pan"])
    monkeypatch.setattr(bridge_app, "lost_target_search", defaults["lost_target_search"])
    monkeypatch.setattr(bridge_app, "search_lcd_expression", defaults["search_lcd_expression"])
    monkeypatch.setattr(bridge_app, "lost_search_delay_sec", defaults["lost_search_delay_sec"])
    monkeypatch.setattr(bridge_app, "motion_edge_margin_pct", defaults["motion_edge_margin_pct"])
    monkeypatch.setattr(bridge_app, "track_home_timeout_sec", defaults["track_home_timeout_sec"])
    monkeypatch.setattr(bridge_app, "idle_boredom_enabled", defaults["idle_boredom_enabled"])
    monkeypatch.setattr(bridge_app, "idle_boredom_move_enabled", defaults["idle_boredom_move_enabled"])
    monkeypatch.setattr(bridge_app, "live_monitor_enabled", defaults["live_monitor_enabled"])
    monkeypatch.setattr(bridge_app, "manual_ptz_hold_until", 0.0)
    monkeypatch.setattr(bridge_app, "servo_moving", False)
    monkeypatch.setattr(bridge_app, "servo_motion_mask_until", 0.0)
    monkeypatch.setattr(bridge_app, "face_lock_until", 0.0)
    monkeypatch.setattr(bridge_app, "last_track_target_ts", 0.0)
    monkeypatch.setattr(bridge_app, "next_boredom_ts", 0.0)
    monkeypatch.setattr(bridge_app, "at_home_position", True)
    monkeypatch.setattr(bridge_app, "tracking_active_target", "idle")
    monkeypatch.setattr(bridge_app, "_shared_http_client", None)


@pytest.fixture()
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "bridge_settings.json"
    monkeypatch.setattr(bridge_app, "SETTINGS_PATH", str(path))
    _restore_default_globals(monkeypatch)
    return path


@pytest.fixture()
def mocked_http_calls(monkeypatch):
    calls: list = []

    def _factory(*_args, **_kwargs):
        return _FakeAsyncClient(calls)

    monkeypatch.setattr(httpx, "AsyncClient", _factory)
    return calls


@pytest.fixture()
def client(settings_file, mocked_http_calls, monkeypatch):
    async def fake_send_core_ptz(*_args, **_kwargs):
        return {"applied": True, "mocked": True}

    async def fake_send_core_event(*_args, **_kwargs):
        return True

    async def fake_fetch_core_home_pos(_client):
        return (162, 115)

    monkeypatch.setattr(bridge_app, "send_core_ptz", fake_send_core_ptz)
    monkeypatch.setattr(bridge_app, "send_core_event", fake_send_core_event)
    monkeypatch.setattr(bridge_app, "fetch_core_home_pos", fake_fetch_core_home_pos)

    return TestClient(bridge_app.app)
