import json
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

try:
    import cv2

    HAS_REAL_CV2 = True
except Exception:
    HAS_REAL_CV2 = False
    _stub = types.ModuleType("cv2")
    _stub.data = types.SimpleNamespace(haarcascades="")

    class _DummyCascade:
        def __init__(self, *_a, **_kw):
            pass

        def detectMultiScale(self, *_a, **_kw):
            return []

    _stub.CascadeClassifier = _DummyCascade
    sys.modules["cv2"] = _stub
    cv2 = _stub

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

import app as bridge_app  # noqa: E402


def _make_jpeg(bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".jpg", bgr)
    assert ok
    return buf.tobytes()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    settings_file = tmp_path / "bridge_settings.json"
    monkeypatch.setattr(bridge_app, "SETTINGS_PATH", str(settings_file))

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


def test_health_and_control_ui_structure(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert "tracking_mode" in data
    assert "lcd_wake_mode" in data

    ui = client.get("/")
    assert ui.status_code == 200
    html = ui.text
    for title in ("아바타 설정", "LCD 모드", "자동 서보 트래킹 모드", "추가 탐색", "실시간 인식 모니터"):
        assert title in html
    assert "Reset (기본값 복원)" in html
    assert "재시작 (CoreS3)" in html
    # Discarded Wi-Fi scan/switch UI must not exist
    assert "감도 스캔" not in html
    assert "wifi_switch" not in html


def test_settings_update_persistence_and_reset(client, tmp_path):
    r1 = client.post("/api/wake_mode", json={"mode": "motion", "face_idle_timeout_sec": 15})
    assert r1.status_code == 200
    assert r1.json()["lcd_wake_mode"] == "motion"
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
        },
    )
    assert r2.status_code == 200
    body = r2.json()
    assert body["tracking_mode"] == "face"
    assert body["invert_pan"] is True
    assert body["motion_edge_margin_pct"] == 25
    assert body["track_home_timeout_sec"] == 45

    saved = json.loads((tmp_path / "bridge_settings.json").read_text(encoding="utf-8"))
    assert saved["lcd_wake_mode"] == "motion"
    assert saved["tracking_mode"] == "face"
    assert saved["motion_edge_margin_pct"] == 25

    r_reset = client.post("/api/settings/reset")
    assert r_reset.status_code == 200
    assert bridge_app.tracking_mode == bridge_app.DEFAULT_SETTINGS["tracking_mode"]
    assert bridge_app.motion_edge_margin_pct == bridge_app.DEFAULT_SETTINGS["motion_edge_margin_pct"]


def test_onvif_device_media_and_ptz_soap(client):
    headers = {"Host": "192.168.0.10:8088", "Content-Type": "application/soap+xml"}

    def soap_req(action_xml: str) -> str:
        return (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
            f"<s:Body>{action_xml}</s:Body>"
            "</s:Envelope>"
        )

    r_info = client.post("/onvif/device_service", content=soap_req("<GetDeviceInformation/>"), headers=headers)
    assert r_info.status_code == 200
    assert "GetDeviceInformationResponse" in r_info.text

    r_caps = client.post("/onvif/device_service", content=soap_req("<GetCapabilities/>"), headers=headers)
    assert r_caps.status_code == 200
    assert "http://192.168.0.10:8088/onvif/media_service" in r_caps.text

    r_uri = client.post("/onvif/media_service", content=soap_req("<GetStreamUri/>"), headers=headers)
    assert r_uri.status_code == 200
    assert "rtsp://192.168.0.10:8554/stackchan" in r_uri.text

    r_stop = client.post("/onvif/ptz_service", content=soap_req("<Stop/>"), headers=headers)
    assert r_stop.status_code == 200
    assert "StopResponse" in r_stop.text

    r_unknown = client.post("/onvif/device_service", content=soap_req("<SetHostname/>"), headers=headers)
    assert r_unknown.status_code == 200
    assert "SetHostnameResponse" in r_unknown.text


def test_manual_ptz_hold_timer():
    rem = bridge_app.refresh_manual_ptz_hold("unit_test")
    assert rem > 0.0
    assert bridge_app.ptz_hold_remaining() > 0.0


@pytest.mark.skipif(not HAS_REAL_CV2, reason="cv2 native DLL unavailable on host")
def test_analyze_frame_detects_motion_and_ignores_static():
    frame1 = np.zeros((240, 320, 3), dtype=np.uint8)
    frame2 = frame1.copy()
    cv2.rectangle(frame2, (200, 80), (300, 180), (255, 255, 255), -1)

    _, motion1, _, _, _, _, _, prev_gray, _ = bridge_app.analyze_frame(_make_jpeg(frame1), None)
    assert motion1 is False
    assert prev_gray is not None

    # Identical frame -> no motion
    _, motion_same, _, _, _, _, _, prev_gray2, _ = bridge_app.analyze_frame(_make_jpeg(frame1), prev_gray)
    assert motion_same is False

    # Changed frame -> motion detected on right side (cx > 0)
    _, motion_diff, _, motion_center, _, motion_box, ratio, _, _ = bridge_app.analyze_frame(
        _make_jpeg(frame2), prev_gray2
    )
    assert motion_diff is True
    assert ratio >= bridge_app.MOTION_MIN_AREA_RATIO
    assert motion_box is not None
    assert motion_center is not None
    assert motion_center[0] > 0.0
