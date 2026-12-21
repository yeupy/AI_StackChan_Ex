import asyncio
import datetime
import json
import logging
import os
import random
import time
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from typing import Optional, Tuple

import cv2
import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("nas-bridge")

CORES3_IP = os.getenv("CORES3_IP", "192.168.0.12")
CORES3_HTTP_PORT = int(os.getenv("CORES3_HTTP_PORT", "80"))
CORES3_BASE_URL = f"http://{CORES3_IP}:{CORES3_HTTP_PORT}"
NAS_IP = os.getenv("NAS_IP", "192.168.0.10")
GO2RTC_API_URL = os.getenv("GO2RTC_API_URL", "http://127.0.0.1:1984")
RTSP_URL = os.getenv("RTSP_URL", f"rtsp://{NAS_IP}:8554/stackchan")
BRIDGE_PORT = int(os.getenv("BRIDGE_PORT", "8088"))

DETECT_FPS = max(0.5, min(5.0, float(os.getenv("DETECT_FPS", "1.5"))))
FACE_IDLE_TIMEOUT_SEC = int(os.getenv("FACE_IDLE_TIMEOUT_SEC", "10"))
MANUAL_PTZ_HOLD_SEC = float(os.getenv("MANUAL_PTZ_HOLD_SEC", "10"))
MOTION_MIN_AREA_RATIO = float(os.getenv("MOTION_MIN_AREA_RATIO", "0.015"))
FACE_CONFIRM_FRAMES = max(1, int(os.getenv("FACE_CONFIRM_FRAMES", "2")))

VALID_WAKE_MODES = ("off", "motion", "face", "always")
VALID_TRACKING_MODES = ("off", "motion", "face", "hybrid")
VALID_AVATAR_FACES = ("default", "cat", "dog", "bmp", "oled")
VALID_EXPRESSIONS = ("neutral", "happy", "angry", "sad", "doubt", "sleepy")
SETTINGS_PATH = os.getenv("SETTINGS_PATH", "/app/logs/bridge_settings.json")

# Auto servo tracking parameters (agreed via /grill-me)
TRACK_DEADZONE = float(os.getenv("TRACK_DEADZONE", "0.15"))  # ±15% of frame (-0.5..+0.5)
TRACK_PAN_GAIN = float(os.getenv("TRACK_PAN_GAIN", "34.0"))  # max ~17 deg at edge (0.5)
TRACK_TILT_GAIN = float(os.getenv("TRACK_TILT_GAIN", "18.0"))  # gentler tilt: max ~9 deg at edge
TRACK_PAN_MAX_STEP = int(os.getenv("TRACK_PAN_MAX_STEP", "18"))
TRACK_TILT_MAX_STEP = int(os.getenv("TRACK_TILT_MAX_STEP", "10"))
TRACK_MOVE_DURATION_MS = int(os.getenv("TRACK_MOVE_DURATION_MS", "350"))
SERVO_MOTION_MASK_SEC = float(os.getenv("SERVO_MOTION_MASK_SEC", "0.65"))
FACE_LOCK_GRACE_SEC = float(os.getenv("FACE_LOCK_GRACE_SEC", "3.0"))

DEFAULT_SETTINGS = {
    "avatar_face": os.getenv("AVATAR_FACE", "default").strip().lower(),
    "lcd_wake_mode": os.getenv("LCD_WAKE_MODE", "face").strip().lower(),
    "face_idle_timeout_sec": int(os.getenv("FACE_IDLE_TIMEOUT_SEC", "10")),
    "tracking_mode": os.getenv("TRACKING_MODE", "hybrid").strip().lower(),
    "invert_pan": os.getenv("TRACK_INVERT_PAN", "false").lower() == "true",
    "lost_target_search": os.getenv("LOST_TARGET_SEARCH", "true").lower() == "true",
    "search_lcd_expression": os.getenv("SEARCH_LCD_EXPRESSION", "true").lower() == "true",
    "lost_search_delay_sec": float(os.getenv("LOST_SEARCH_DELAY_SEC", "10")),
    "motion_edge_margin_pct": int(os.getenv("MOTION_EDGE_MARGIN_PCT", "20")),
    "track_home_timeout_sec": float(os.getenv("TRACK_HOME_TIMEOUT_SEC", "30")),
    "idle_boredom_enabled": os.getenv("IDLE_BOREDOM_ENABLED", "true").lower() == "true",
    "idle_boredom_move_enabled": os.getenv("IDLE_BOREDOM_MOVE_ENABLED", "true").lower() == "true",
    "live_monitor_enabled": True,
}
if DEFAULT_SETTINGS["avatar_face"] not in VALID_AVATAR_FACES:
    DEFAULT_SETTINGS["avatar_face"] = "default"
if DEFAULT_SETTINGS["lcd_wake_mode"] not in VALID_WAKE_MODES:
    DEFAULT_SETTINGS["lcd_wake_mode"] = "face"
if DEFAULT_SETTINGS["tracking_mode"] not in VALID_TRACKING_MODES:
    DEFAULT_SETTINGS["tracking_mode"] = "hybrid"


def _load_settings() -> dict:
    cfg = dict(DEFAULT_SETTINGS)
    try:
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if not isinstance(saved, dict):
                    logger.warning("[CFG] Invalid settings format in %s (expected JSON object)", SETTINGS_PATH)
                    return cfg
                if saved.get("avatar_face") in VALID_AVATAR_FACES:
                    cfg["avatar_face"] = saved["avatar_face"]
                if saved.get("lcd_wake_mode") in VALID_WAKE_MODES:
                    cfg["lcd_wake_mode"] = saved["lcd_wake_mode"]
                if isinstance(saved.get("face_idle_timeout_sec"), (int, float)):
                    cfg["face_idle_timeout_sec"] = max(3, min(300, int(saved["face_idle_timeout_sec"])))
                if saved.get("tracking_mode") in VALID_TRACKING_MODES:
                    cfg["tracking_mode"] = saved["tracking_mode"]
                if isinstance(saved.get("invert_pan"), bool):
                    cfg["invert_pan"] = saved["invert_pan"]
                if isinstance(saved.get("lost_target_search"), bool):
                    cfg["lost_target_search"] = saved["lost_target_search"]
                if isinstance(saved.get("search_lcd_expression"), bool):
                    cfg["search_lcd_expression"] = saved["search_lcd_expression"]
                if isinstance(saved.get("lost_search_delay_sec"), (int, float)):
                    cfg["lost_search_delay_sec"] = max(1.0, min(60.0, float(saved["lost_search_delay_sec"])))
                if isinstance(saved.get("motion_edge_margin_pct"), (int, float)):
                    cfg["motion_edge_margin_pct"] = max(5, min(40, int(saved["motion_edge_margin_pct"])))
                if isinstance(saved.get("track_home_timeout_sec"), (int, float)):
                    cfg["track_home_timeout_sec"] = max(5.0, min(300.0, float(saved["track_home_timeout_sec"])))
                if isinstance(saved.get("idle_boredom_enabled"), bool):
                    cfg["idle_boredom_enabled"] = saved["idle_boredom_enabled"]
                if isinstance(saved.get("idle_boredom_move_enabled"), bool):
                    cfg["idle_boredom_move_enabled"] = saved["idle_boredom_move_enabled"]
                if isinstance(saved.get("live_monitor_enabled"), bool):
                    cfg["live_monitor_enabled"] = saved["live_monitor_enabled"]
    except Exception as exc:
        logger.warning("[CFG] Failed to load %s: %s", SETTINGS_PATH, exc)
    return cfg


def _save_settings() -> None:
    try:
        parent = os.path.dirname(SETTINGS_PATH)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "avatar_face": avatar_face,
                    "lcd_wake_mode": lcd_wake_mode,
                    "face_idle_timeout_sec": face_idle_timeout_sec,
                    "tracking_mode": tracking_mode,
                    "invert_pan": track_invert_pan,
                    "lost_target_search": lost_target_search,
                    "search_lcd_expression": search_lcd_expression,
                    "lost_search_delay_sec": lost_search_delay_sec,
                    "motion_edge_margin_pct": motion_edge_margin_pct,
                    "track_home_timeout_sec": track_home_timeout_sec,
                    "idle_boredom_enabled": idle_boredom_enabled,
                    "idle_boredom_move_enabled": idle_boredom_move_enabled,
                    "live_monitor_enabled": live_monitor_enabled,
                },
                f,
            )
    except Exception as exc:
        logger.warning("[CFG] Failed to save %s: %s", SETTINGS_PATH, exc)


_init_cfg = _load_settings()
avatar_face: str = _init_cfg["avatar_face"]
lcd_wake_mode: str = _init_cfg["lcd_wake_mode"]
face_idle_timeout_sec: int = _init_cfg["face_idle_timeout_sec"]
tracking_mode: str = _init_cfg["tracking_mode"]
track_invert_pan: bool = _init_cfg["invert_pan"]
lost_target_search: bool = _init_cfg["lost_target_search"]
search_lcd_expression: bool = _init_cfg["search_lcd_expression"]
lost_search_delay_sec: float = _init_cfg["lost_search_delay_sec"]
motion_edge_margin_pct: int = _init_cfg["motion_edge_margin_pct"]
track_home_timeout_sec: float = _init_cfg["track_home_timeout_sec"]
idle_boredom_enabled: bool = _init_cfg["idle_boredom_enabled"]
idle_boredom_move_enabled: bool = _init_cfg["idle_boredom_move_enabled"]
live_monitor_enabled: bool = _init_cfg["live_monitor_enabled"]

# Relative pan/tilt step in degrees for ONVIF ContinuousMove/RelativeMove
PTZ_PAN_STEP_DEG = int(os.getenv("PTZ_PAN_STEP_DEG", "15"))
PTZ_TILT_STEP_DEG = int(os.getenv("PTZ_TILT_STEP_DEG", "10"))
PTZ_CONT_PAN_STEP = int(os.getenv("PTZ_CONT_PAN_STEP", "10"))
PTZ_CONT_TILT_STEP = int(os.getenv("PTZ_CONT_TILT_STEP", "6"))
PTZ_CONT_INTERVAL_SEC = float(os.getenv("PTZ_CONT_INTERVAL_SEC", "0.25"))
PTZ_CONT_MAX_SEC = float(os.getenv("PTZ_CONT_MAX_SEC", "8.0"))

# Runtime state
manual_ptz_hold_until: float = 0.0
servo_moving: bool = False
servo_motion_mask_until: float = 0.0
face_lock_until: float = 0.0
last_track_target_ts: float = 0.0
last_track_dir_pan: int = 0   # -1, 0, +1 (last pan step sign)
last_track_dir_tilt: int = 0  # -1, 0, +1 (last tilt step sign)
last_track_kind: str = "idle"  # face_lock | motion
last_track_pos: Tuple[float, float] = (0.0, 0.0)
had_active_track_since_search: bool = False
lost_search_task: Optional[asyncio.Task] = None
tracking_active_target: str = "idle"  # idle | motion | face_lock | searching
at_home_position: bool = True
cached_home_pos: Tuple[int, int] = (150, 85)
cached_servo_limits: dict = {"lx": 0, "ux": 300, "ly": 0, "uy": 122}
next_boredom_ts: float = 0.0
last_face_state: bool = False
last_event_sent_ts: float = 0.0
consecutive_face_hits: int = 0
continuous_ptz_task: Optional[asyncio.Task] = None
latest_debug_jpeg: bytes = b""
latest_debug_requested_ts: float = 0.0
latest_vision_info: dict = {
    "motion_ratio_pct": 0.0,
    "face_box": None,
    "motion_box": None,
    "in_servo_mask": False,
}
onvif_trace: list = []
_shared_http_client: Optional[httpx.AsyncClient] = None


def get_http_client() -> httpx.AsyncClient:
    """Return a shared AsyncClient to avoid per-request client setup and keep-alive churn."""
    global _shared_http_client
    if _shared_http_client is None or getattr(_shared_http_client, "is_closed", False):
        _shared_http_client = httpx.AsyncClient(
            limits=httpx.Limits(max_keepalive_connections=8, max_connections=16)
        )
    return _shared_http_client


async def close_http_client() -> None:
    global _shared_http_client
    client = _shared_http_client
    _shared_http_client = None
    if client is not None and not getattr(client, "is_closed", False):
        await client.aclose()


def _decode_preview_frame(jpeg_bytes: bytes) -> Optional[np.ndarray]:
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    return cv2.resize(bgr, (320, 240))


stats = {
    "snapshots_ok": 0,
    "snapshots_err": 0,
    "face_events_sent": 0,
    "motion_events_sent": 0,
    "manual_ptz_received": 0,
    "manual_ptz_dropped_by_core": 0,
    "auto_track_blocked_by_hold": 0,
    "auto_track_moves": 0,
    "auto_home_returns": 0,
    "lost_searches_started": 0,
    "boredom_sleepy_count": 0,
    "boredom_move_count": 0,
}

# Load OpenCV built-in Haar cascade (zero external model download, low CPU on J3455)
CASCADE_PATH = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
face_cascade = cv2.CascadeClassifier(CASCADE_PATH)


def ptz_hold_remaining() -> float:
    return max(0.0, manual_ptz_hold_until - time.monotonic())


def _next_boredom_delay() -> float:
    lo = max(5.0, float(track_home_timeout_sec))
    hi = max(lo, 60.0)
    return random.uniform(lo, hi)


def stop_lost_search() -> None:
    global lost_search_task
    if lost_search_task is not None and not lost_search_task.done():
        lost_search_task.cancel()
    lost_search_task = None


def is_servo_busy() -> bool:
    """True while a servo move command is in flight, executing, or MJPEG buffer is settling."""
    return servo_moving or (time.monotonic() < servo_motion_mask_until)


async def lost_target_search_sequence(dir_pan: int, dir_tilt: int) -> None:
    """Expressive search sequence when tracked target disappears.
    Detection (motion + face) is paused while servo is moving and active only during scan waits:
    1) +20 deg in last pan/tilt direction (350ms) -> 2.0s scan wait (sets y_origin)
    2) Curious tilt up 10 deg (220ms) -> 2.0s scan wait
    3) Curious tilt down 10 deg below y_origin (+20 deg, 260ms) -> 2.0s scan wait
    4) Return to y_origin (-10 deg, 450ms) -> 4.0s scan wait
    5) Disappointed slow move: opposite X 20 deg + tilt down 10 deg (850ms)
    """
    global tracking_active_target, at_home_position, last_track_target_ts, servo_moving
    tracking_active_target = "searching"
    stats["lost_searches_started"] += 1
    logger.info("[SEARCH] Starting lost-target search (dir_pan=%d, dir_tilt=%d)", dir_pan, dir_tilt)

    async def move_and_settle(client: httpx.AsyncClient, pan: int, tilt: int, duration_ms: int) -> bool:
        global servo_moving, at_home_position
        if ptz_hold_remaining() > 0.0 or not lost_target_search or tracking_mode == "off":
            return False
        servo_moving = True
        try:
            ack = await send_core_ptz(client, "auto_track", "relative", pan, tilt, duration_ms)
            if not ack.get("applied"):
                return False
            at_home_position = False
            # Wait for physical servo travel + MJPEG pipeline settle before reopening scan window
            await asyncio.sleep(max(0.1, duration_ms / 1000.0) + SERVO_MOTION_MASK_SEC)
            return True
        finally:
            servo_moving = False

    async def show_search_expr(client: httpx.AsyncClient, expr: str) -> None:
        if search_lcd_expression and lcd_wake_mode != "off":
            await send_core_event(client, face_detected=False, motion_detected=True, expression=expr)

    try:
        client = get_http_client()
        if True:
            # Start search: LCD ON + doubt expression
            await show_search_expr(client, "doubt")

            # Step 1: 20 deg in last movement direction (pan & tilt) -> 2.0s scan wait
            step1_pan = dir_pan * 20
            step1_tilt = dir_tilt * 20
            if step1_pan != 0 or step1_tilt != 0:
                if not await move_and_settle(client, step1_pan, step1_tilt, 350):
                    return
            await asyncio.sleep(2.0)

            # Step 2: Curious tilt up 10 deg from y_origin (220ms) -> 2.0s scan wait
            await show_search_expr(client, "doubt")
            if not await move_and_settle(client, 0, -10, 220):
                return
            await asyncio.sleep(2.0)

            # Step 3: Curious tilt down 10 deg below y_origin (+20 deg, 260ms) -> 2.0s scan wait
            await show_search_expr(client, "doubt")
            if not await move_and_settle(client, 0, 20, 260):
                return
            await asyncio.sleep(2.0)

            # Step 4: Return to y_origin (-10 deg, 450ms) -> 4.0s scan wait
            await show_search_expr(client, "doubt")
            if not await move_and_settle(client, 0, -10, 450):
                return
            await asyncio.sleep(4.0)

            # Step 5: Slow disappointed move -> sad expression, then neutral -> 10s default LCD OFF
            await show_search_expr(client, "sad")
            opp_pan = (-dir_pan * 20) if dir_pan != 0 else 0
            if await move_and_settle(client, opp_pan, 10, 850):
                last_track_target_ts = time.monotonic()
            await asyncio.sleep(1.2)
            await show_search_expr(client, "neutral")
            logger.info("[SEARCH] Lost-target search completed (neutral -> 10s auto LCD OFF)")
    except asyncio.CancelledError:
        servo_moving = False
        logger.info("[SEARCH] Lost-target search cancelled (target reacquired or interrupted)")
        raise
    finally:
        servo_moving = False
        if tracking_active_target == "searching":
            tracking_active_target = "idle"


def refresh_manual_ptz_hold(reason: str = "manual_ptz") -> float:
    global manual_ptz_hold_until
    stop_lost_search()
    manual_ptz_hold_until = time.monotonic() + MANUAL_PTZ_HOLD_SEC
    logger.info("[PTZ] Manual PTZ hold refreshed (+%.1fs, reason=%s)", MANUAL_PTZ_HOLD_SEC, reason)
    return MANUAL_PTZ_HOLD_SEC


async def send_core_event(
    client: httpx.AsyncClient,
    face_detected: bool,
    motion_detected: bool,
    expression: str = "neutral",
) -> None:
    payload = {
        "face_detected": face_detected,
        "motion_detected": motion_detected,
        "expression": expression,
        "face_idle_timeout_sec": int(face_idle_timeout_sec),
    }
    try:
        resp = await client.post(f"{CORES3_BASE_URL}/api/cctv/event", json=payload, timeout=2.0)
        if resp.status_code == 200:
            if face_detected:
                stats["face_events_sent"] += 1
            elif motion_detected:
                stats["motion_events_sent"] += 1
        else:
            logger.warning("[EVENT] CoreS3 HTTP %d: %s", resp.status_code, resp.text[:120])
    except Exception as exc:
        logger.warning("[EVENT] Failed to send to CoreS3: %s", exc)


async def fetch_core_home_pos(client: httpx.AsyncClient) -> Tuple[int, int]:
    """Read servo center & limits from CoreS3 /config so auto-home, ONVIF Home, and boredom radius match."""
    global cached_home_pos, cached_servo_limits
    try:
        resp = await client.get(f"{CORES3_BASE_URL}/config", timeout=2.0)
        if resp.status_code == 200:
            servo = resp.json().get("basic", {}).get("servo", {})
            center = servo.get("center", {})
            lower = servo.get("lower_limit", {})
            upper = servo.get("upper_limit", {})
            hx = int(center.get("x", cached_home_pos[0]))
            hy = int(center.get("y", cached_home_pos[1]))
            cached_home_pos = (hx, hy)
            cached_servo_limits = {
                "lx": int(lower.get("x", cached_servo_limits["lx"])),
                "ux": int(upper.get("x", cached_servo_limits["ux"])),
                "ly": int(lower.get("y", cached_servo_limits["ly"])),
                "uy": int(upper.get("y", cached_servo_limits["uy"])),
            }
    except Exception as exc:
        logger.debug("[CFG] Failed to fetch CoreS3 center config: %s", exc)
    return cached_home_pos


async def send_core_ptz(
    client: httpx.AsyncClient,
    source: str,
    mode: str,
    pan: int,
    tilt: int,
    duration_ms: int = 400,
) -> dict:
    global servo_motion_mask_until, at_home_position
    payload = {
        "source": source,
        "mode": mode,
        "pan": pan,
        "tilt": tilt,
        "duration_ms": duration_ms,
    }
    # PRE-MASK before HTTP call so frames captured while servo starts moving are never treated as motion
    if mode != "stop":
        servo_motion_mask_until = max(
            servo_motion_mask_until,
            time.monotonic() + (duration_ms / 1000.0) + SERVO_MOTION_MASK_SEC + 0.35,
        )
    try:
        resp = await client.post(f"{CORES3_BASE_URL}/api/cctv/ptz", json=payload, timeout=2.0)
        data = resp.json() if resp.status_code == 200 else {"applied": False, "reason": f"http_{resp.status_code}"}
        if data.get("applied", False) and mode != "stop":
            servo_motion_mask_until = max(
                servo_motion_mask_until,
                time.monotonic() + (duration_ms / 1000.0) + SERVO_MOTION_MASK_SEC,
            )
            at_home_position = (
                abs(int(data.get("current_pan", -999)) - cached_home_pos[0]) <= 3
                and abs(int(data.get("current_tilt", -999)) - cached_home_pos[1]) <= 3
            )
        if source == "manual_ptz":
            stats["manual_ptz_received"] += 1
            if not data.get("applied", False):
                stats["manual_ptz_dropped_by_core"] += 1
                # CoreS3 dropped movement due to 2s petting servo hold -> still keep 10s hold refreshed
                refresh_manual_ptz_hold(reason=f"core_dropped:{data.get('reason', 'unknown')}")
        logger.info("[PTZ] CoreS3 ack: %s", json.dumps(data))
        return data
    except Exception as exc:
        logger.warning("[PTZ] Failed to send to CoreS3: %s", exc)
        return {"applied": False, "reason": str(exc)}


def analyze_frame(
    jpeg_bytes: bytes,
    prev_gray: Optional[np.ndarray],
) -> Tuple[
    bool,
    bool,
    Optional[Tuple[float, float]],
    Optional[Tuple[float, float]],
    Optional[Tuple[int, int, int, int]],
    Optional[Tuple[int, int, int, int]],
    float,
    Optional[np.ndarray],
    Optional[np.ndarray],
]:
    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return False, False, None, None, None, None, 0.0, prev_gray, None

    small = cv2.resize(bgr, (320, 240))
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (11, 11), 0)

    motion_detected = False
    motion_center: Optional[Tuple[float, float]] = None
    motion_box: Optional[Tuple[int, int, int, int]] = None
    changed_ratio = 0.0
    if prev_gray is not None:
        diff = cv2.absdiff(prev_gray, blurred)
        _, thresh = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)
        changed_ratio = float(np.count_nonzero(thresh)) / float(thresh.size)
        motion_detected = changed_ratio >= MOTION_MIN_AREA_RATIO
        if motion_detected:
            dilated = cv2.dilate(thresh, None, iterations=2)
            contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if contours:
                largest = max(contours, key=cv2.contourArea)
                if cv2.contourArea(largest) >= 200:
                    mx, my, mw, mh = cv2.boundingRect(largest)
                    motion_box = (mx, my, mw, mh)
                    mcx = (mx + mw / 2.0) / 320.0 - 0.5  # -0.5 .. +0.5
                    mcy = (my + mh / 2.0) / 240.0 - 0.5
                    motion_center = (mcx, mcy)

    faces = face_cascade.detectMultiScale(
        gray,
        scaleFactor=1.15,
        minNeighbors=5,
        minSize=(36, 36),
    )

    face_detected = len(faces) > 0
    face_center: Optional[Tuple[float, float]] = None
    face_box: Optional[Tuple[int, int, int, int]] = None
    if face_detected:
        # Pick largest face
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        face_box = (int(x), int(y), int(w), int(h))
        cx = (x + w / 2.0) / 320.0 - 0.5  # -0.5 .. +0.5
        cy = (y + h / 2.0) / 240.0 - 0.5
        face_center = (cx, cy)

    return face_detected, motion_detected, face_center, motion_center, face_box, motion_box, changed_ratio, blurred, small


def render_debug_frame(
    small_bgr: np.ndarray,
    face_box: Optional[Tuple[int, int, int, int]],
    confirmed_face: bool,
    motion_box: Optional[Tuple[int, int, int, int]],
    active_target: str,
    in_servo_mask: bool,
    changed_ratio: float,
    ptz_hold_sec: float,
) -> bytes:
    img = small_bgr.copy()
    h, w = img.shape[:2]

    # 1) Outer edge-exit search zone boundary (magenta; outside this box = outer N% exit zone)
    ex = int(round(w * (motion_edge_margin_pct / 100.0)))
    ey = int(round(h * (motion_edge_margin_pct / 100.0)))
    if ex > 2 and ey > 2 and (w - ex) > ex and (h - ey) > ey:
        cv2.rectangle(img, (ex, ey), (w - ex, h - ey), (220, 100, 220), 1)

    # 2) Center ±15% deadzone box & crosshair
    dx = int(w * TRACK_DEADZONE)
    dy = int(h * TRACK_DEADZONE)
    cx0, cy0 = w // 2, h // 2
    cv2.rectangle(img, (cx0 - dx, cy0 - dy), (cx0 + dx, cy0 + dy), (110, 110, 110), 1)
    cv2.drawMarker(img, (cx0, cy0), (140, 140, 140), cv2.MARKER_CROSS, 10, 1)

    # 2) Motion bounding box (amber/orange)
    if motion_box is not None and not in_servo_mask:
        mx, my, mw, mh = motion_box
        mcx, mcy = mx + mw // 2, my + mh // 2
        cv2.rectangle(img, (mx, my), (mx + mw, my + mh), (0, 180, 255), 2)
        cv2.circle(img, (mcx, mcy), 3, (0, 180, 255), -1)
        cv2.putText(img, "MOTION", (mx, max(12, my - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 180, 255), 1, cv2.LINE_AA)
        if active_target == "motion":
            cv2.arrowedLine(img, (cx0, cy0), (mcx, mcy), (0, 180, 255), 1, tipLength=0.18)

    # 3) Face bounding box (bright green when confirmed, cyan when 1-frame candidate)
    if face_box is not None:
        fx, fy, fw, fh = face_box
        fcx, fcy = fx + fw // 2, fy + fh // 2
        color = (60, 235, 90) if confirmed_face else (220, 220, 60)
        label = "FACE LOCK" if confirmed_face else "FACE?"
        cv2.rectangle(img, (fx, fy), (fx + fw, fy + fh), color, 2)
        cv2.circle(img, (fcx, fcy), 4, color, -1)
        cv2.putText(img, label, (fx, max(12, fy - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)
        if active_target == "face_lock":
            cv2.arrowedLine(img, (cx0, cy0), (fcx, fcy), color, 2, tipLength=0.18)

    # 4) Top HUD bar
    cv2.rectangle(img, (0, 0), (w, 20), (18, 18, 22), -1)
    if ptz_hold_sec > 0.0:
        hud = f"PTZ HOLD {ptz_hold_sec:.1f}s"
        hud_col = (80, 170, 255)
    elif in_servo_mask:
        hud = f"{active_target.upper()} | SERVO MASK"
        hud_col = (180, 180, 255)
    else:
        hud = f"{active_target.upper()} | MOT:{changed_ratio * 100:.1f}%"
        hud_col = (90, 235, 120) if active_target == "face_lock" else ((0, 200, 255) if active_target in ("motion", "searching") else (200, 200, 200))
    cv2.putText(img, hud, (6, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.43, hud_col, 1, cv2.LINE_AA)

    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    return buf.tobytes() if ok else b""


async def detection_worker(stop_event: asyncio.Event) -> None:
    global last_face_state, last_event_sent_ts, consecutive_face_hits
    global face_lock_until, last_track_target_ts, tracking_active_target, at_home_position
    global last_track_dir_pan, last_track_dir_tilt, last_track_kind, last_track_pos
    global had_active_track_since_search, lost_search_task, next_boredom_ts
    global latest_debug_jpeg, latest_vision_info

    interval = 1.0 / DETECT_FPS
    prev_gray: Optional[np.ndarray] = None

    logger.info(
        "[WORKER] Started low-FPS detector (%.2f FPS, confirm=%d, wake=%s, track=%s)",
        DETECT_FPS,
        FACE_CONFIRM_FRAMES,
        lcd_wake_mode,
        tracking_mode,
    )

    async with httpx.AsyncClient() as client:
        await fetch_core_home_pos(client)
        last_track_target_ts = time.monotonic()
        next_boredom_ts = time.monotonic() + _next_boredom_delay()

        while not stop_event.is_set():
            loop_t0 = time.monotonic()
            try:
                snap_url = f"{GO2RTC_API_URL}/api/frame.jpeg?src=stackchan_raw_video"
                resp = await client.get(snap_url, timeout=2.5)
                if resp.status_code == 200 and resp.content:
                    stats["snapshots_ok"] += 1
                    now = time.monotonic()
                    in_servo_mask = is_servo_busy()

                    if in_servo_mask:
                        # Pause BOTH motion and face detection while servo is moving/settling
                        raw_face = False
                        raw_motion = False
                        face_center = None
                        motion_center = None
                        face_box = None
                        motion_box = None
                        changed_ratio = 0.0
                        prev_gray = None
                        consecutive_face_hits = 0
                        small_bgr = None
                        if live_monitor_enabled and (now - latest_debug_requested_ts) < 10.0:
                            small_bgr = await asyncio.to_thread(_decode_preview_frame, resp.content)
                    else:
                        (
                            raw_face,
                            raw_motion,
                            face_center,
                            motion_center,
                            face_box,
                            motion_box,
                            changed_ratio,
                            blurred,
                            small_bgr,
                        ) = await asyncio.to_thread(analyze_frame, resp.content, prev_gray)
                        prev_gray = blurred

                    motion_detected = False if in_servo_mask else raw_motion

                    latest_vision_info = {
                        "motion_ratio_pct": round(changed_ratio * 100.0, 2),
                        "face_box": list(face_box) if face_box else None,
                        "motion_box": list(motion_box) if motion_box else None,
                        "in_servo_mask": in_servo_mask,
                    }

                    # Hysteresis: require FACE_CONFIRM_FRAMES consecutive detections to suppress chattering
                    if raw_face:
                        consecutive_face_hits += 1
                    else:
                        consecutive_face_hits = 0

                    confirmed_face = consecutive_face_hits >= FACE_CONFIRM_FRAMES

                    # Apply lcd_wake_mode:
                    # - "off":    never send remote wake events (local petting still wakes LCD)
                    # - "face":   wake LCD only on confirmed face detection (ignore plain motion)
                    # - "motion": wake LCD on either face or motion detection
                    # - "always": keep LCD always ON (happy on face, neutral otherwise; yields during search)
                    if lcd_wake_mode == "off":
                        if last_face_state:
                            await send_core_event(client, face_detected=False, motion_detected=False, expression="neutral")
                            last_face_state = False
                            last_event_sent_ts = now
                    elif lcd_wake_mode == "always":
                        search_running_now = lost_search_task is not None and not lost_search_task.done()
                        if not search_running_now:
                            should_send = (
                                confirmed_face != last_face_state
                                or (now - last_event_sent_ts) >= 4.0
                            )
                            if should_send:
                                await send_core_event(
                                    client,
                                    face_detected=confirmed_face,
                                    motion_detected=True,
                                    expression="happy" if confirmed_face else "neutral",
                                )
                                last_face_state = confirmed_face
                                last_event_sent_ts = now
                    elif lcd_wake_mode == "face":
                        should_send = (
                            confirmed_face != last_face_state
                            or (confirmed_face and (now - last_event_sent_ts) >= 2.0)
                        )
                        if should_send:
                            await send_core_event(
                                client,
                                face_detected=confirmed_face,
                                motion_detected=False,
                                expression="happy" if confirmed_face else "neutral",
                            )
                            last_face_state = confirmed_face
                            last_event_sent_ts = now
                    else:  # "motion"
                        should_send = (
                            confirmed_face != last_face_state
                            or ((confirmed_face or motion_detected) and (now - last_event_sent_ts) >= 2.0)
                        )
                        if should_send:
                            await send_core_event(
                                client,
                                face_detected=confirmed_face,
                                motion_detected=motion_detected,
                                expression="happy" if confirmed_face else "neutral",
                            )
                            last_face_state = confirmed_face
                            last_event_sent_ts = now

                    # --- Auto Servo Tracking (off | motion | face | hybrid) ---
                    if tracking_mode != "off":
                        track_center: Optional[Tuple[float, float]] = None
                        target_kind = "idle"

                        if tracking_mode == "face":
                            if confirmed_face and face_center is not None:
                                track_center = face_center
                                target_kind = "face_lock"
                                face_lock_until = now + FACE_LOCK_GRACE_SEC
                        elif tracking_mode == "motion":
                            if motion_detected and motion_center is not None:
                                track_center = motion_center
                                target_kind = "motion"
                        elif tracking_mode == "hybrid":
                            # Tier 2 (priority): Face lock-on with grace window (capped by lost_search_delay_sec)
                            # Note: do NOT refresh last_track_target_ts during grace so lost_search_delay_sec
                            # counts directly from the last actual detection.
                            if confirmed_face and face_center is not None:
                                track_center = face_center
                                target_kind = "face_lock"
                                face_lock_until = now + min(FACE_LOCK_GRACE_SEC, lost_search_delay_sec)
                            elif now < face_lock_until:
                                # Hold steady during face-lock grace window so we don't jump to motion
                                target_kind = "face_lock"
                            # Tier 1: Motion tracking when no face lock is active
                            elif motion_detected and motion_center is not None:
                                track_center = motion_center
                                target_kind = "motion"

                        if track_center is not None:
                            # Target found/reacquired -> immediately cancel any ongoing lost-target search
                            if lost_search_task is not None and not lost_search_task.done():
                                stop_lost_search()
                            tracking_active_target = target_kind
                            last_track_target_ts = now
                            last_track_kind = target_kind
                            last_track_pos = track_center
                            if ptz_hold_remaining() > 0.0:
                                stats["auto_track_blocked_by_hold"] += 1
                            elif not in_servo_mask:
                                cx, cy = track_center
                                pan_sign = 1.0 if track_invert_pan else -1.0
                                pan_delta = 0
                                tilt_delta = 0
                                if abs(cx) > TRACK_DEADZONE:
                                    pan_delta = int(round(pan_sign * cx * TRACK_PAN_GAIN))
                                    pan_delta = max(-TRACK_PAN_MAX_STEP, min(TRACK_PAN_MAX_STEP, pan_delta))
                                    if abs(pan_delta) < 4:
                                        pan_delta = 4 if pan_delta >= 0 else -4
                                if abs(cy) > TRACK_DEADZONE:
                                    tilt_delta = int(round(cy * TRACK_TILT_GAIN))
                                    tilt_delta = max(-TRACK_TILT_MAX_STEP, min(TRACK_TILT_MAX_STEP, tilt_delta))
                                    if abs(tilt_delta) < 3:
                                        tilt_delta = 3 if tilt_delta >= 0 else -3
                                if pan_delta != 0 or tilt_delta != 0:
                                    ack = await send_core_ptz(
                                        client,
                                        "auto_track",
                                        "relative",
                                        pan_delta,
                                        tilt_delta,
                                        TRACK_MOVE_DURATION_MS,
                                    )
                                    if ack.get("applied"):
                                        stats["auto_track_moves"] += 1
                                        at_home_position = False
                                        last_track_dir_pan = 1 if pan_delta > 0 else (-1 if pan_delta < 0 else 0)
                                        last_track_dir_tilt = 1 if tilt_delta > 0 else (-1 if tilt_delta < 0 else 0)
                                        had_active_track_since_search = True
                        else:
                            search_running = lost_search_task is not None and not lost_search_task.done()
                            if search_running:
                                tracking_active_target = "searching"
                            else:
                                tracking_active_target = target_kind
                                # Trigger lost-target search after lost_search_delay_sec of no target.
                                # For motion-only targets, require the last seen position to be in the outer
                                # motion_edge_margin_pct% zone (|cx| or |cy| >= 0.5 - pct/100).
                                edge_thresh = max(0.10, 0.5 - (motion_edge_margin_pct / 100.0))
                                motion_exited_edge = (
                                    abs(last_track_pos[0]) >= edge_thresh or abs(last_track_pos[1]) >= edge_thresh
                                )
                                eligible_for_search = (
                                    last_track_kind == "face_lock" or motion_exited_edge
                                )
                                if (
                                    lost_target_search
                                    and had_active_track_since_search
                                    and target_kind == "idle"
                                    and ptz_hold_remaining() <= 0.0
                                    and not in_servo_mask
                                    and (last_track_dir_pan != 0 or last_track_dir_tilt != 0)
                                    and (now - last_track_target_ts) >= lost_search_delay_sec
                                ):
                                    had_active_track_since_search = False
                                    face_lock_until = 0.0
                                    if eligible_for_search:
                                        lost_search_task = asyncio.create_task(
                                            lost_target_search_sequence(last_track_dir_pan, last_track_dir_tilt)
                                        )
                                    else:
                                        logger.info(
                                            "[SEARCH] Skipped (motion stopped near center: %.2f, %.2f)",
                                            last_track_pos[0],
                                            last_track_pos[1],
                                        )
                                # Idle auto-return to CoreS3 Center (blocked during search & 10s manual PTZ hold)
                                elif (
                                    not at_home_position
                                    and ptz_hold_remaining() <= 0.0
                                    and not in_servo_mask
                                    and (now - last_track_target_ts) >= track_home_timeout_sec
                                ):
                                    hx, hy = await fetch_core_home_pos(client)
                                    logger.info("[TRACK] Idle %.0fs -> returning slowly to CoreS3 Center (%d, %d)", track_home_timeout_sec, hx, hy)
                                    ack = await send_core_ptz(client, "auto_track", "absolute", hx, hy, 1500)
                                    if ack.get("applied"):
                                        stats["auto_home_returns"] += 1
                                        at_home_position = True
                                        last_track_target_ts = now
                                        next_boredom_ts = now + _next_boredom_delay()
                                # Idle boredom behavior: only runs AFTER at_home_position == True (auto-home completed)
                                elif (
                                    (idle_boredom_enabled or idle_boredom_move_enabled)
                                    and at_home_position
                                    and target_kind == "idle"
                                    and ptz_hold_remaining() <= 0.0
                                    and not in_servo_mask
                                    and now >= next_boredom_ts
                                ):
                                    can_sleepy = idle_boredom_enabled and (lcd_wake_mode != "off")
                                    can_move = idle_boredom_move_enabled
                                    if can_sleepy and can_move:
                                        do_sleepy = random.random() < 0.5
                                    elif can_sleepy:
                                        do_sleepy = True
                                    elif can_move:
                                        do_sleepy = False
                                    else:
                                        next_boredom_ts = now + _next_boredom_delay()
                                        do_sleepy = None

                                    if do_sleepy is True:
                                        try:
                                            resp_e = await client.post(
                                                f"{CORES3_BASE_URL}/api/cctv/expression",
                                                json={"expression": "sleepy", "revert_ms": 5000},
                                                timeout=3.0,
                                            )
                                            if resp_e.status_code == 200:
                                                stats["boredom_sleepy_count"] += 1
                                                logger.info("[BOREDOM] Triggered sleepy expression (5s -> neutral)")
                                        except Exception as exc:
                                            logger.debug("[BOREDOM] sleepy expression error: %s", exc)
                                        next_boredom_ts = now + _next_boredom_delay()
                                    elif do_sleepy is False:
                                        hx, hy = await fetch_core_home_pos(client)
                                        lx = cached_servo_limits["lx"]
                                        ux = cached_servo_limits["ux"]
                                        ly = cached_servo_limits["ly"]
                                        uy = cached_servo_limits["uy"]
                                        x_min = int(round(hx - (hx - lx) * 0.5))
                                        x_max = int(round(hx + (ux - hx) * 0.5))
                                        y_min = int(round(hy - (hy - ly) * 0.5))
                                        y_max = int(round(hy + (uy - hy) * 0.5))
                                        tx, ty = hx, hy
                                        for _ in range(6):
                                            tx = random.randint(min(x_min, x_max), max(x_min, x_max))
                                            ty = random.randint(min(y_min, y_max), max(y_min, y_max))
                                            if abs(tx - hx) >= 12 or abs(ty - hy) >= 8:
                                                break
                                        logger.info("[BOREDOM] Random look (%d, %d) within ±50%% of home (%d, %d)", tx, ty, hx, hy)
                                        if lcd_wake_mode != "off":
                                            await send_core_event(client, face_detected=False, motion_detected=True, expression="neutral")
                                        ack = await send_core_ptz(client, "auto_track", "absolute", tx, ty, 1200)
                                        if ack.get("applied"):
                                            stats["boredom_move_count"] += 1
                                            at_home_position = False
                                            last_track_target_ts = now
                                            # Next random move will only schedule after auto-home return completes
                                            next_boredom_ts = now + _next_boredom_delay()
                                        else:
                                            next_boredom_ts = now + 15.0
                    else:
                        stop_lost_search()
                        tracking_active_target = "idle"

                    # Render live annotated debug frame only while monitor is ON and UI viewer is active
                    if live_monitor_enabled and small_bgr is not None and (now - latest_debug_requested_ts) < 10.0:
                        latest_debug_jpeg = await asyncio.to_thread(
                            render_debug_frame,
                            small_bgr,
                            face_box,
                            confirmed_face,
                            motion_box,
                            tracking_active_target,
                            in_servo_mask,
                            changed_ratio,
                            ptz_hold_remaining(),
                        )
                else:
                    stats["snapshots_err"] += 1
            except Exception as exc:
                stats["snapshots_err"] += 1
                logger.debug("[WORKER] Snapshot poll error: %s", exc)

            elapsed = time.monotonic() - loop_t0
            sleep_sec = max(0.05, interval - elapsed)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sleep_sec)
            except asyncio.TimeoutError:
                pass


def stop_continuous_ptz() -> None:
    global continuous_ptz_task
    if continuous_ptz_task is not None and not continuous_ptz_task.done():
        continuous_ptz_task.cancel()
    continuous_ptz_task = None


async def continuous_ptz_loop(vx: float, vy: float) -> None:
    pan_step = int(round(-vx * PTZ_CONT_PAN_STEP))
    if abs(vx) > 0.01 and pan_step == 0:
        pan_step = -5 if vx > 0 else 5
    tilt_step = int(round(-vy * PTZ_CONT_TILT_STEP))
    if abs(vy) > 0.01 and tilt_step == 0:
        tilt_step = 4 if vy < 0 else -4
    if pan_step == 0 and tilt_step == 0:
        return

    deadline = time.monotonic() + PTZ_CONT_MAX_SEC
    prev_pos = None
    stagnant_count = 0
    step_duration_ms = max(150, int(PTZ_CONT_INTERVAL_SEC * 950))

    try:
        client = get_http_client()
        while time.monotonic() < deadline:
            t0 = time.monotonic()
            refresh_manual_ptz_hold(reason="onvif_ContinuousMove")
            ack = await send_core_ptz(client, "manual_ptz", "relative", pan_step, tilt_step, step_duration_ms)
            if ack.get("applied"):
                cur_pos = (ack.get("current_pan"), ack.get("current_tilt"))
                if prev_pos is not None and cur_pos == prev_pos:
                    stagnant_count += 1
                    if stagnant_count >= 2:
                        logger.info("[PTZ] ContinuousMove reached servo limit at %s", cur_pos)
                        break
                else:
                    stagnant_count = 0
                prev_pos = cur_pos
            elapsed = time.monotonic() - t0
            sleep_sec = max(0.05, PTZ_CONT_INTERVAL_SEC - elapsed)
            await asyncio.sleep(sleep_sec)
    except asyncio.CancelledError:
        logger.debug("[PTZ] ContinuousMove stopped")
        raise


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop_event = asyncio.Event()
    get_http_client()
    worker_task = asyncio.create_task(detection_worker(stop_event))
    try:
        yield
    finally:
        stop_lost_search()
        stop_continuous_ptz()
        stop_event.set()
        await worker_task
        await close_http_client()


app = FastAPI(title="StackChan NAS Bridge (Phase 1)", lifespan=lifespan)


def soap_envelope(body_xml: str) -> Response:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
        'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
        'xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" '
        'xmlns:tt="http://www.onvif.org/ver10/schema">'
        f"<s:Body>{body_xml}</s:Body>"
        "</s:Envelope>"
    )
    return Response(content=xml, media_type="application/soap+xml; charset=utf-8")


def extract_soap_action_and_root(raw_xml: bytes) -> Tuple[str, Optional[ET.Element]]:
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return "", None
    body = None
    for elem in root:
        if elem.tag.endswith("Body"):
            body = elem
            break
    if body is None or len(body) == 0:
        return "", root
    action_elem = body[0]
    action_name = action_elem.tag.split("}")[-1]
    return action_name, action_elem


def parse_ptz_xy(action_elem: ET.Element, target_tag: str) -> Tuple[float, float]:
    for elem in action_elem.iter():
        if elem.tag.endswith(target_tag):
            try:
                x = float(elem.attrib.get("x", "0"))
                y = float(elem.attrib.get("y", "0"))
                return x, y
            except ValueError:
                return 0.0, 0.0
    return 0.0, 0.0


@app.get("/api/debug/frame.jpg")
async def debug_frame():
    global latest_debug_requested_ts
    if not live_monitor_enabled:
        return Response(status_code=204)
    latest_debug_requested_ts = time.monotonic()
    if not latest_debug_jpeg:
        return Response(status_code=204)
    return Response(
        content=latest_debug_jpeg,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/", response_class=HTMLResponse)
async def control_page():
    return """<!DOCTYPE html>
<html lang="ko">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>StackChan NAS Bridge</title>
<style>
  *{box-sizing:border-box}
  body{font-family:system-ui,sans-serif;max-width:1040px;margin:1.5rem auto;padding:0 1rem;background:#111;color:#eee}
  .layout{display:grid;grid-template-columns:1fr 1fr;gap:1rem;align-items:start}
  @media (max-width:820px){.layout{grid-template-columns:1fr}}
  .card{background:#1c1c1e;border:1px solid #333;border-radius:10px;padding:1.2rem;margin-bottom:1rem}
  h2{margin:0 0 .8rem;font-size:1.08rem;display:flex;justify-content:space-between;align-items:center;gap:.5rem}
  .badge{font-size:.76rem;padding:.2rem .55rem;border-radius:999px;background:#2a2a2e;color:#9ca3af;font-weight:600;border:1px solid #444;cursor:pointer}
  .badge.live{background:#064e3b;color:#34d399;border-color:#059669}
  .btns{display:flex;gap:.5rem;flex-wrap:wrap;margin-top:.6rem}
  button{flex:1;min-width:84px;padding:.65rem .45rem;border:1px solid #444;border-radius:8px;background:#2a2a2e;color:#eee;font-size:.88rem;cursor:pointer}
  button.active{background:#2563eb;border-color:#3b82f6;font-weight:700}
  button.reset-btn{flex:0 0 auto;background:#3f1d1d;border-color:#7f1d1d;color:#fca5a5;padding:.45rem .85rem;font-size:.84rem}
  button.reset-btn:hover{background:#5c2323}
  button.restart-btn{flex:0 0 auto;background:#1e3a5f;border-color:#2563eb;color:#93c5fd;padding:.45rem .85rem;font-size:.84rem}
  button.restart-btn:hover{background:#1d4ed8;color:#fff}
  .col-left .sub-title{margin-top:.85rem;margin-bottom:.35rem;font-size:.86rem;color:#9ca3af;font-weight:700}
  .expr-btns{display:grid;grid-template-columns:repeat(3,1fr);gap:.45rem;margin-top:.35rem}
  .expr-btns button{min-width:0;padding:.52rem .35rem;font-size:.84rem}
  .expr-btns button:active{background:#1d4ed8}
  .meta{margin-top:.75rem;color:#9ca3af;font-size:.86rem;line-height:1.55}
  label.chk{display:inline-flex;align-items:center;gap:.45rem;margin-top:.7rem;font-size:.88rem;color:#d1d5db;cursor:pointer}
  label.chk.disabled{opacity:.42;cursor:not-allowed;pointer-events:none}
  .num-row{display:flex;align-items:center;justify-content:space-between;gap:.6rem;margin-top:.75rem;font-size:.88rem;color:#d1d5db}
  .num-row input[type=number]{width:78px;padding:.38rem .5rem;border:1px solid #444;border-radius:6px;background:#141416;color:#fff;font-size:.9rem;text-align:right}
  .footer-row{display:flex;justify-content:flex-end;margin-top:1rem;padding-top:.8rem;border-top:1px solid #2e2e32}
  .live-wrap{background:#000;border:1px solid #333;border-radius:8px;overflow:hidden;aspect-ratio:4/3;display:flex;align-items:center;justify-content:center;color:#6b7280;font-size:.9rem}
  .live-wrap img{width:100%;height:100%;object-fit:contain;display:block}
  .legend{display:flex;gap:.9rem;flex-wrap:wrap;margin-top:.6rem;font-size:.8rem;color:#9ca3af}
  .dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.3rem;vertical-align:middle}
  .stats-box{margin-top:.75rem;padding:.75rem .9rem;background:#141416;border:1px solid #2e2e32;border-radius:8px;font-size:.86rem;line-height:1.6;color:#d1d5db}
  .stats-box b{color:#fff}
  .wifi-hist{margin-top:.65rem;padding-top:.6rem;border-top:1px solid #2e2e32;font-size:.82rem;color:#9ca3af;line-height:1.55}
  .wifi-hist-title{font-weight:700;color:#d1d5db;margin-bottom:.25rem}
  .wifi-hist ul{margin:0;padding-left:1.1rem}
  .wifi-hist li{margin:.15rem 0}
  .rssi-good{color:#34d399;font-weight:700}
  .rssi-mid{color:#fbbf24;font-weight:700}
  .rssi-weak{color:#f87171;font-weight:700}
</style></head>
<body>
<div class="layout">
  <div class="col-left">
    <div class="card">
      <h2>아바타 설정</h2>
      <div class="btns">
        <button id="f-default" onclick="setFace('default')">기본</button>
        <button id="f-cat" onclick="setFace('cat')">고양이</button>
        <button id="f-dog" onclick="setFace('dog')">강아지</button>
        <button id="f-bmp" onclick="setFace('bmp')">BMP</button>
        <button id="f-oled" onclick="setFace('oled')">OLED</button>
      </div>
      <div class="sub-title">표정 테스트 (3초 후 Neutral 복귀)</div>
      <div class="expr-btns">
        <button onclick="runExpr('neutral')">Neutral</button>
        <button onclick="runExpr('happy')">Happy</button>
        <button onclick="runExpr('angry')">Angry</button>
        <button onclick="runExpr('sad')">Sad</button>
        <button onclick="runExpr('doubt')">Doubt</button>
        <button onclick="runExpr('sleepy')">Sleepy</button>
      </div>
      <label class="chk"><input type="checkbox" id="idle-boredom" onchange="setOpt({idle_boredom_enabled:this.checked})"> 심심이 표현 사용 (랜덤 sleepy)</label><br>
      <label class="chk"><input type="checkbox" id="idle-boredom-move" onchange="setOpt({idle_boredom_move_enabled:this.checked})"> 심심이 두리번 사용 (홈 복귀 후 랜덤 이동)</label>
      <div id="f-status" class="meta">불러오는 중...</div>
    </div>
    <div class="card">
      <h2>LCD 모드</h2>
      <div class="btns">
        <button id="w-off" onclick="setWake('off')">off (끄기)</button>
        <button id="w-motion" onclick="setWake('motion')">motion (모션+얼굴)</button>
        <button id="w-face" onclick="setWake('face')">face (얼굴만)</button>
        <button id="w-always" onclick="setWake('always')">always (항상)</button>
      </div>
      <div class="num-row">
        <span>LCD OFF 타임아웃 (초)</span>
        <input type="number" id="lcd-timeout" min="3" max="300" step="1" onchange="setWakeTimeout(Number(this.value))">
      </div>
      <div id="w-status" class="meta">불러오는 중...</div>
    </div>
    <div class="card">
      <h2>자동 서보 트래킹 모드</h2>
      <div class="btns">
        <button id="t-off" onclick="setTrack('off')">off (끄기)</button>
        <button id="t-motion" onclick="setTrack('motion')">motion (모션)</button>
        <button id="t-face" onclick="setTrack('face')">face (얼굴)</button>
        <button id="t-hybrid" onclick="setTrack('hybrid')">hybrid (모션→얼굴)</button>
      </div>
      <label class="chk"><input type="checkbox" id="invert-pan" onchange="setOpt({invert_pan:this.checked})"> 좌우(Pan) 추적 방향 반전</label>
      <div class="num-row">
        <span>미감지 시 홈 자동 복귀 타임 (초)</span>
        <input type="number" id="home-timeout" min="5" max="300" step="1" onchange="setOpt({track_home_timeout_sec:Number(this.value)})">
      </div>
    </div>
    <div class="card">
      <h2>추가 탐색</h2>
      <label class="chk"><input type="checkbox" id="lost-search" onchange="setOpt({lost_target_search:this.checked})"> 대상 소실 시 추가 탐색 (갸우뚱 탐색)</label><br>
      <label class="chk" id="search-lcd-wrap"><input type="checkbox" id="search-lcd" onchange="setOpt({search_lcd_expression:this.checked})"> 추가 탐색 시 LCD 표정 사용 (doubt → sad → neutral)</label>
      <div class="num-row">
        <span>추가 탐색 작동 미감지 시간 (초)</span>
        <input type="number" id="search-delay" min="1" max="60" step="1" onchange="setOpt({lost_search_delay_sec:Number(this.value)})">
      </div>
      <div class="num-row">
        <span>이탈 조건 범위 (외곽 %)</span>
        <input type="number" id="edge-margin" min="5" max="40" step="1" onchange="setOpt({motion_edge_margin_pct:Number(this.value)})">
      </div>
    </div>
    <div style="display:flex;justify-content:flex-end;gap:.5rem;margin-bottom:1rem">
      <button class="reset-btn" onclick="resetDefaults()">Reset (기본값 복원)</button>
      <button id="restart-btn" class="restart-btn" onclick="restartCore()">재시작 (CoreS3)</button>
    </div>
  </div>
  <div class="col-right">
    <div class="card">
      <h2>
        <span>실시간 인식 모니터</span>
        <button id="live-toggle" class="badge live" onclick="toggleMonitor()">LIVE ON</button>
      </h2>
      <div class="live-wrap">
        <img id="live-img" alt="Live detection feed" />
        <span id="live-off-msg" style="display:none">실시간 인식 모니터 꺼짐</span>
      </div>
      <div class="legend">
        <span><i class="dot" style="background:#3ceb5a"></i>얼굴 락온</span>
        <span><i class="dot" style="background:#ffb400"></i>모션 영역</span>
        <span><i class="dot" style="background:#dc64dc"></i><span id="edge-legend">이탈 범위 (외곽 20%)</span></span>
        <span><i class="dot" style="background:#777"></i>중앙 데드존 (±15%)</span>
      </div>
      <div id="t-status" class="stats-box">불러오는 중...</div>
    </div>
  </div>
</div>
<script>
let monitorOn = true;
let pollTimer = null;

function applyMonitorUI(on){
  monitorOn = !!on;
  const btn = document.getElementById('live-toggle');
  const img = document.getElementById('live-img');
  const msg = document.getElementById('live-off-msg');
  btn.textContent = monitorOn ? 'LIVE ON' : 'LIVE OFF';
  btn.classList.toggle('live', monitorOn);
  img.style.display = monitorOn ? 'block' : 'none';
  msg.style.display = monitorOn ? 'none' : 'inline';
  if(monitorOn){
    if(!pollTimer) pollFrame();
  } else {
    if(pollTimer){ clearTimeout(pollTimer); pollTimer = null; }
    img.removeAttribute('src');
  }
}

async function refresh(){
  try {
    const r = await fetch('/health'); const h = await r.json();
    for(const f of ['default','cat','dog','bmp','oled']){
      document.getElementById('f-'+f).classList.toggle('active', h.avatar_face===f);
    }
    document.getElementById('f-status').textContent = '현재 얼굴: ' + (h.avatar_face || 'default');
    for(const m of ['off','motion','face','always']){
      document.getElementById('w-'+m).classList.toggle('active', h.lcd_wake_mode===m);
    }
    for(const m of ['off','motion','face','hybrid']){
      document.getElementById('t-'+m).classList.toggle('active', h.tracking_mode===m);
    }
    document.getElementById('invert-pan').checked = !!h.track_invert_pan;
    document.getElementById('lost-search').checked = !!h.lost_target_search;
    document.getElementById('idle-boredom').checked = !!h.idle_boredom_enabled;
    document.getElementById('idle-boredom-move').checked = !!h.idle_boredom_move_enabled;
    const lcdOff = h.lcd_wake_mode === 'off';
    const sl = document.getElementById('search-lcd');
    sl.checked = !!h.search_lcd_expression;
    sl.disabled = lcdOff;
    document.getElementById('search-lcd-wrap').classList.toggle('disabled', lcdOff);
    const lt = document.getElementById('lcd-timeout');
    if(document.activeElement !== lt) lt.value = h.face_idle_timeout_sec;
    const sd = document.getElementById('search-delay');
    if(document.activeElement !== sd) sd.value = h.lost_search_delay_sec;
    const em = document.getElementById('edge-margin');
    if(document.activeElement !== em) em.value = h.motion_edge_margin_pct;
    document.getElementById('edge-legend').textContent = '이탈 범위 (외곽 ' + h.motion_edge_margin_pct + '%)';
    const ht = document.getElementById('home-timeout');
    if(document.activeElement !== ht) ht.value = h.track_home_timeout_sec;
    if(monitorOn !== !!h.live_monitor_enabled) applyMonitorUI(!!h.live_monitor_enabled);

    document.getElementById('w-status').textContent = '현재 모드: ' + h.lcd_wake_mode + ' (로컬 쓰다듬기는 항상 동작)';
    const v = h.vision || {};
    const maskStr = v.in_servo_mask ? 'ON' : 'OFF';
    document.getElementById('t-status').innerHTML =
      '모드: <b>' + h.tracking_mode + '</b> | 상태: <b>' + h.tracking_target + '</b> | 모션율: <b>' + (v.motion_ratio_pct ?? 0) + '%</b><br>' +
      '홈(Center): (' + h.home_pos[0] + ', ' + h.home_pos[1] + ') | 서보마스크: ' + maskStr + ' | 수동PTZ홀드: ' + h.manual_ptz_hold_rem_sec + 's<br>' +
      '추적: <b>' + h.stats.auto_track_moves + '</b> | 탐색: <b>' + h.stats.lost_searches_started + '</b> | 홈복귀: ' + h.stats.auto_home_returns;
  } catch (e) {}
}

function pollFrame(){
  pollTimer = null;
  if(!monitorOn) return;
  const img = document.getElementById('live-img');
  const next = new Image();
  next.onload = () => {
    if(monitorOn){
      img.src = next.src;
      pollTimer = setTimeout(pollFrame, 550);
    }
  };
  next.onerror = () => {
    if(monitorOn) pollTimer = setTimeout(pollFrame, 1000);
  };
  next.src = '/api/debug/frame.jpg?t=' + Date.now();
}

async function toggleMonitor(){
  const nextState = !monitorOn;
  applyMonitorUI(nextState);
  await setOpt({live_monitor_enabled: nextState});
}
async function setFace(face){
  await fetch('/api/avatar_face',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({face})});
  refresh();
}
async function runExpr(expression){
  const el = document.getElementById('f-status');
  el.textContent = '표정 실행: ' + expression + ' (3초 후 Neutral 복귀)';
  await fetch('/api/avatar_expression',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expression, duration_ms: 3000})});
}
async function setWake(mode){
  const lcdOff = mode === 'off';
  const sl = document.getElementById('search-lcd');
  sl.disabled = lcdOff;
  document.getElementById('search-lcd-wrap').classList.toggle('disabled', lcdOff);
  await fetch('/api/wake_mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});
  refresh();
}
async function setWakeTimeout(sec){
  await fetch('/api/wake_mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({face_idle_timeout_sec:sec})});
  refresh();
}
async function setTrack(mode){
  await fetch('/api/tracking_mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});
  refresh();
}
async function setOpt(payload){
  await fetch('/api/tracking_mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  refresh();
}
async function resetDefaults(){
  await fetch('/api/settings/reset',{method:'POST'});
  await refresh();
  applyMonitorUI(true);
}
async function restartCore(){
  if(!confirm('스택찬(CoreS3)을 재시작할까요?')) return;
  const btn = document.getElementById('restart-btn');
  btn.disabled = true;
  btn.textContent = '재시작 중...';
  try {
    await fetch('/api/core_restart',{method:'POST'});
  } finally {
    setTimeout(() => {
      btn.disabled = false;
      btn.textContent = '재시작 (CoreS3)';
      refresh();
    }, 5000);
  }
}
refresh();
pollFrame();
setInterval(refresh, 1500);
</script></body></html>"""


@app.post("/api/avatar_face")
async def set_avatar_face(request: Request):
    global avatar_face
    body = await request.json()
    face = str(body.get("face", "")).strip().lower()
    if face not in VALID_AVATAR_FACES:
        raise HTTPException(status_code=400, detail=f"face must be one of {VALID_AVATAR_FACES}")
    try:
        client = get_http_client()
        resp = await client.post(f"{CORES3_BASE_URL}/api/cctv/face", json={"face": face}, timeout=4.0)
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"CoreS3 HTTP {resp.status_code}: {resp.text[:120]}")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    avatar_face = face
    _save_settings()
    logger.info("[CFG] avatar_face changed -> %s", avatar_face)
    return {"status": "ok", "face": avatar_face}


@app.post("/api/avatar_expression")
async def trigger_avatar_expression(request: Request):
    body = await request.json()
    expr = str(body.get("expression", "neutral")).strip().lower()
    if expr not in VALID_EXPRESSIONS:
        raise HTTPException(status_code=400, detail=f"expression must be one of {VALID_EXPRESSIONS}")
    duration_ms = max(500, min(30000, int(body.get("duration_ms", 3000))))
    try:
        client = get_http_client()
        resp = await client.post(
            f"{CORES3_BASE_URL}/api/cctv/expression",
            json={"expression": expr, "duration_ms": duration_ms},
            timeout=4.0,
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=502, detail=f"CoreS3 HTTP {resp.status_code}: {resp.text[:120]}")
        return resp.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.get("/api/wake_mode")
async def get_wake_mode():
    return {
        "mode": lcd_wake_mode,
        "face_idle_timeout_sec": face_idle_timeout_sec,
        "allowed": list(VALID_WAKE_MODES),
    }


@app.post("/api/wake_mode")
async def set_wake_mode(request: Request):
    global lcd_wake_mode, face_idle_timeout_sec
    body = await request.json()
    if "mode" in body:
        mode = str(body.get("mode", "")).strip().lower()
        if mode not in VALID_WAKE_MODES:
            raise HTTPException(status_code=400, detail=f"mode must be one of {VALID_WAKE_MODES}")
        lcd_wake_mode = mode
    if "face_idle_timeout_sec" in body:
        face_idle_timeout_sec = max(3, min(300, int(body["face_idle_timeout_sec"])))
    _save_settings()
    logger.info(
        "[CFG] lcd_wake_mode=%s timeout=%ds search_lcd_expression=%s",
        lcd_wake_mode,
        face_idle_timeout_sec,
        search_lcd_expression,
    )
    return {
        "status": "ok",
        "mode": lcd_wake_mode,
        "face_idle_timeout_sec": face_idle_timeout_sec,
        "search_lcd_expression": search_lcd_expression,
    }


@app.get("/api/tracking_mode")
async def get_tracking_mode():
    return {
        "mode": tracking_mode,
        "allowed": list(VALID_TRACKING_MODES),
        "invert_pan": track_invert_pan,
        "lost_target_search": lost_target_search,
        "search_lcd_expression": search_lcd_expression,
        "lost_search_delay_sec": lost_search_delay_sec,
        "motion_edge_margin_pct": motion_edge_margin_pct,
        "track_home_timeout_sec": track_home_timeout_sec,
        "idle_boredom_enabled": idle_boredom_enabled,
        "idle_boredom_move_enabled": idle_boredom_move_enabled,
        "live_monitor_enabled": live_monitor_enabled,
        "target": tracking_active_target,
        "home_pos": list(cached_home_pos),
    }


@app.post("/api/tracking_mode")
async def set_tracking_mode(request: Request):
    global tracking_mode, track_invert_pan, lost_target_search, search_lcd_expression
    global lost_search_delay_sec, motion_edge_margin_pct, track_home_timeout_sec
    global idle_boredom_enabled, idle_boredom_move_enabled, live_monitor_enabled
    global face_lock_until, last_track_target_ts, next_boredom_ts
    body = await request.json()
    if "mode" in body:
        mode = str(body.get("mode", "")).strip().lower()
        if mode not in VALID_TRACKING_MODES:
            raise HTTPException(status_code=400, detail=f"mode must be one of {VALID_TRACKING_MODES}")
        tracking_mode = mode
        face_lock_until = 0.0
        last_track_target_ts = time.monotonic()
        if mode == "off":
            stop_lost_search()
    if "invert_pan" in body:
        track_invert_pan = bool(body["invert_pan"])
    if "lost_target_search" in body:
        lost_target_search = bool(body["lost_target_search"])
        if not lost_target_search:
            stop_lost_search()
    if "search_lcd_expression" in body:
        search_lcd_expression = bool(body["search_lcd_expression"])
    if "lost_search_delay_sec" in body:
        lost_search_delay_sec = max(1.0, min(60.0, float(body["lost_search_delay_sec"])))
    if "motion_edge_margin_pct" in body:
        motion_edge_margin_pct = max(5, min(40, int(body["motion_edge_margin_pct"])))
    if "track_home_timeout_sec" in body:
        track_home_timeout_sec = max(5.0, min(300.0, float(body["track_home_timeout_sec"])))
    if "idle_boredom_enabled" in body:
        idle_boredom_enabled = bool(body["idle_boredom_enabled"])
        if idle_boredom_enabled:
            next_boredom_ts = time.monotonic() + _next_boredom_delay()
    if "idle_boredom_move_enabled" in body:
        idle_boredom_move_enabled = bool(body["idle_boredom_move_enabled"])
        if idle_boredom_move_enabled:
            next_boredom_ts = time.monotonic() + _next_boredom_delay()
    if "live_monitor_enabled" in body:
        live_monitor_enabled = bool(body["live_monitor_enabled"])
    _save_settings()
    logger.info(
        "[CFG] tracking_mode=%s invert_pan=%s lost_search=%s search_lcd=%s delay=%.1fs edge=%d%% home=%.1fs boredom=%s/%s monitor=%s",
        tracking_mode,
        track_invert_pan,
        lost_target_search,
        search_lcd_expression,
        lost_search_delay_sec,
        motion_edge_margin_pct,
        track_home_timeout_sec,
        idle_boredom_enabled,
        idle_boredom_move_enabled,
        live_monitor_enabled,
    )
    return {
        "status": "ok",
        "mode": tracking_mode,
        "invert_pan": track_invert_pan,
        "lost_target_search": lost_target_search,
        "search_lcd_expression": search_lcd_expression,
        "lost_search_delay_sec": lost_search_delay_sec,
        "motion_edge_margin_pct": motion_edge_margin_pct,
        "track_home_timeout_sec": track_home_timeout_sec,
        "idle_boredom_enabled": idle_boredom_enabled,
        "idle_boredom_move_enabled": idle_boredom_move_enabled,
        "live_monitor_enabled": live_monitor_enabled,
    }


@app.post("/api/core_restart")
async def trigger_core_restart():
    stop_lost_search()
    stop_continuous_ptz()
    try:
        client = get_http_client()
        resp = await client.post(f"{CORES3_BASE_URL}/config/restart", timeout=4.0)
        logger.info("[SYS] CoreS3 restart requested -> HTTP %d", resp.status_code)
        return {"status": "ok", "cores3_http": resp.status_code}
    except Exception as exc:
        logger.warning("[SYS] CoreS3 restart request error: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/settings/reset")
async def reset_settings():
    global avatar_face, lcd_wake_mode, face_idle_timeout_sec, tracking_mode, track_invert_pan, lost_target_search, search_lcd_expression
    global lost_search_delay_sec, motion_edge_margin_pct, track_home_timeout_sec
    global idle_boredom_enabled, idle_boredom_move_enabled, live_monitor_enabled
    global face_lock_until, last_track_target_ts, next_boredom_ts
    stop_lost_search()
    avatar_face = DEFAULT_SETTINGS["avatar_face"]
    lcd_wake_mode = DEFAULT_SETTINGS["lcd_wake_mode"]
    face_idle_timeout_sec = DEFAULT_SETTINGS["face_idle_timeout_sec"]
    tracking_mode = DEFAULT_SETTINGS["tracking_mode"]
    track_invert_pan = DEFAULT_SETTINGS["invert_pan"]
    lost_target_search = DEFAULT_SETTINGS["lost_target_search"]
    search_lcd_expression = DEFAULT_SETTINGS["search_lcd_expression"]
    lost_search_delay_sec = DEFAULT_SETTINGS["lost_search_delay_sec"]
    motion_edge_margin_pct = DEFAULT_SETTINGS["motion_edge_margin_pct"]
    track_home_timeout_sec = DEFAULT_SETTINGS["track_home_timeout_sec"]
    idle_boredom_enabled = DEFAULT_SETTINGS["idle_boredom_enabled"]
    idle_boredom_move_enabled = DEFAULT_SETTINGS["idle_boredom_move_enabled"]
    live_monitor_enabled = DEFAULT_SETTINGS["live_monitor_enabled"]
    face_lock_until = 0.0
    last_track_target_ts = time.monotonic()
    next_boredom_ts = time.monotonic() + _next_boredom_delay()
    _save_settings()
    try:
        client = get_http_client()
        await client.post(f"{CORES3_BASE_URL}/api/cctv/face", json={"face": avatar_face}, timeout=3.0)
    except Exception:
        pass
    logger.info("[CFG] All settings reset to defaults")
    return {"status": "ok", "settings": dict(DEFAULT_SETTINGS)}


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "cores3_ip": CORES3_IP,
        "rtsp_url": RTSP_URL,
        "avatar_face": avatar_face,
        "lcd_wake_mode": lcd_wake_mode,
        "face_idle_timeout_sec": face_idle_timeout_sec,
        "tracking_mode": tracking_mode,
        "tracking_target": tracking_active_target,
        "track_invert_pan": track_invert_pan,
        "lost_target_search": lost_target_search,
        "search_lcd_expression": search_lcd_expression,
        "lost_search_delay_sec": lost_search_delay_sec,
        "motion_edge_margin_pct": motion_edge_margin_pct,
        "track_home_timeout_sec": track_home_timeout_sec,
        "idle_boredom_enabled": idle_boredom_enabled,
        "idle_boredom_move_enabled": idle_boredom_move_enabled,
        "live_monitor_enabled": live_monitor_enabled,
        "home_pos": list(cached_home_pos),
        "manual_ptz_hold_rem_sec": round(ptz_hold_remaining(), 2),
        "last_face_state": last_face_state,
        "vision": latest_vision_info,
        "stats": stats,
        "onvif_recent": onvif_trace[-20:],
    }


@app.post("/api/manual_ptz")
async def manual_ptz_http(request: Request):
    """Direct JSON helper for testing manual PTZ + 10s hold outside Surveillance Station."""
    body = await request.json()
    mode = body.get("mode", "relative")
    pan = int(body.get("pan", 0))
    tilt = int(body.get("tilt", 0))
    duration_ms = int(body.get("duration_ms", 400))
    refresh_manual_ptz_hold("http_manual_ptz")
    client = get_http_client()
    ack = await send_core_ptz(client, "manual_ptz", mode, pan, tilt, duration_ms)
    return {
        "nas_ptz_hold_rem_sec": round(ptz_hold_remaining(), 2),
        "core_ack": ack,
    }


@app.post("/onvif/device_service")
@app.post("/onvif/media_service")
@app.post("/onvif/ptz_service")
async def onvif_handler(request: Request):
    raw_body = await request.body()
    action, action_elem = extract_soap_action_and_root(raw_body)
    host_hdr = request.headers.get("host", f"{NAS_IP}:{BRIDGE_PORT}")
    req_host = host_hdr.split(":")[0] if host_hdr else NAS_IP
    base_url = f"http://{req_host}:{BRIDGE_PORT}"
    rtsp_uri = f"rtsp://{req_host}:8554/stackchan"
    snap_uri = f"http://{req_host}:1984/api/frame.jpeg?src=stackchan_raw_video"

    onvif_trace.append({"ts": round(time.time(), 1), "path": request.url.path, "action": action})
    if len(onvif_trace) > 50:
        del onvif_trace[:-50]
    logger.info("[ONVIF] %s action=%s host=%s", request.url.path, action, req_host)

    if action == "GetSystemDateAndTime":
        now = datetime.datetime.now(datetime.timezone.utc)
        return soap_envelope(
            "<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>"
            "<tt:DateTimeType>NTP</tt:DateTimeType>"
            "<tt:DaylightSavings>false</tt:DaylightSavings>"
            "<tt:TimeZone><tt:TZ>KST-9</tt:TZ></tt:TimeZone>"
            "<tt:UTCDateTime>"
            f"<tt:Time><tt:Hour>{now.hour}</tt:Hour><tt:Minute>{now.minute}</tt:Minute><tt:Second>{now.second}</tt:Second></tt:Time>"
            f"<tt:Date><tt:Year>{now.year}</tt:Year><tt:Month>{now.month}</tt:Month><tt:Day>{now.day}</tt:Day></tt:Date>"
            "</tt:UTCDateTime>"
            "</tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>"
        )

    if action == "GetDeviceInformation":
        return soap_envelope(
            "<tds:GetDeviceInformationResponse>"
            "<tds:Manufacturer>M5Stack-StackChan</tds:Manufacturer>"
            "<tds:Model>CoreS3-CCTV-Phase1</tds:Model>"
            "<tds:FirmwareVersion>1.0.0</tds:FirmwareVersion>"
            "<tds:SerialNumber>STACKCHAN-CORES3-01</tds:SerialNumber>"
            "<tds:HardwareId>ESP32S3-GC0308</tds:HardwareId>"
            "</tds:GetDeviceInformationResponse>"
        )

    if action == "GetScopes":
        return soap_envelope(
            "<tds:GetScopesResponse>"
            "<tds:Scopes><tt:ScopeDef>Fixed</tt:ScopeDef><tt:ScopeItem>onvif://www.onvif.org/type/video_encoder</tt:ScopeItem></tds:Scopes>"
            "<tds:Scopes><tt:ScopeDef>Fixed</tt:ScopeDef><tt:ScopeItem>onvif://www.onvif.org/type/audio_encoder</tt:ScopeItem></tds:Scopes>"
            "<tds:Scopes><tt:ScopeDef>Fixed</tt:ScopeDef><tt:ScopeItem>onvif://www.onvif.org/type/ptz</tt:ScopeItem></tds:Scopes>"
            "<tds:Scopes><tt:ScopeDef>Fixed</tt:ScopeDef><tt:ScopeItem>onvif://www.onvif.org/Profile/Streaming</tt:ScopeItem></tds:Scopes>"
            "<tds:Scopes><tt:ScopeDef>Fixed</tt:ScopeDef><tt:ScopeItem>onvif://www.onvif.org/name/StackChan</tt:ScopeItem></tds:Scopes>"
            "</tds:GetScopesResponse>"
        )

    if action == "GetNetworkInterfaces":
        return soap_envelope(
            "<tds:GetNetworkInterfacesResponse>"
            '<tds:NetworkInterfaces token="eth0">'
            "<tt:Enabled>true</tt:Enabled>"
            "<tt:Info><tt:Name>eth0</tt:Name><tt:HwAddress>7c:4f:ad:af:eb:d4</tt:HwAddress><tt:MTU>1500</tt:MTU></tt:Info>"
            "<tt:IPv4><tt:Enabled>true</tt:Enabled><tt:Config>"
            f"<tt:Manual><tt:Address>{req_host}</tt:Address><tt:PrefixLength>24</tt:PrefixLength></tt:Manual>"
            "<tt:DHCP>false</tt:DHCP></tt:Config></tt:IPv4>"
            "</tds:NetworkInterfaces>"
            "</tds:GetNetworkInterfacesResponse>"
        )

    if action == "GetCapabilities":
        return soap_envelope(
            "<tds:GetCapabilitiesResponse><tds:Capabilities>"
            f"<tt:Device><tt:XAddr>{base_url}/onvif/device_service</tt:XAddr>"
            "<tt:Network><tt:IPFilter>false</tt:IPFilter><tt:ZeroConfiguration>false</tt:ZeroConfiguration><tt:IPVersion6>false</tt:IPVersion6><tt:DynDNS>false</tt:DynDNS></tt:Network>"
            "<tt:System><tt:DiscoveryResolve>false</tt:DiscoveryResolve><tt:DiscoveryBye>false</tt:DiscoveryBye><tt:RemoteDiscovery>false</tt:RemoteDiscovery><tt:SystemBackup>false</tt:SystemBackup><tt:SystemLogging>false</tt:SystemLogging><tt:FirmwareUpgrade>false</tt:FirmwareUpgrade><tt:SupportedVersions><tt:Major>2</tt:Major><tt:Minor>0</tt:Minor></tt:SupportedVersions></tt:System>"
            "</tt:Device>"
            f"<tt:Media><tt:XAddr>{base_url}/onvif/media_service</tt:XAddr>"
            "<tt:StreamingCapabilities><tt:RTPMulticast>false</tt:RTPMulticast><tt:RTP_TCP>true</tt:RTP_TCP><tt:RTP_RTSP_TCP>true</tt:RTP_RTSP_TCP></tt:StreamingCapabilities>"
            "</tt:Media>"
            f"<tt:PTZ><tt:XAddr>{base_url}/onvif/ptz_service</tt:XAddr></tt:PTZ>"
            "</tds:Capabilities></tds:GetCapabilitiesResponse>"
        )

    if action == "GetServices":
        return soap_envelope(
            "<tds:GetServicesResponse>"
            "<tds:Service><tds:Namespace>http://www.onvif.org/ver10/device/wsdl</tds:Namespace>"
            f"<tds:XAddr>{base_url}/onvif/device_service</tds:XAddr><tds:Version><tt:Major>2</tt:Major><tt:Minor>0</tt:Minor></tds:Version></tds:Service>"
            "<tds:Service><tds:Namespace>http://www.onvif.org/ver10/media/wsdl</tds:Namespace>"
            f"<tds:XAddr>{base_url}/onvif/media_service</tds:XAddr><tds:Version><tt:Major>2</tt:Major><tt:Minor>0</tt:Minor></tds:Version></tds:Service>"
            "<tds:Service><tds:Namespace>http://www.onvif.org/ver20/ptz/wsdl</tds:Namespace>"
            f"<tds:XAddr>{base_url}/onvif/ptz_service</tds:XAddr><tds:Version><tt:Major>2</tt:Major><tt:Minor>0</tt:Minor></tds:Version></tds:Service>"
            "</tds:GetServicesResponse>"
        )

    if action == "GetServiceCapabilities":
        return soap_envelope("<tds:GetServiceCapabilitiesResponse><tds:Capabilities/></tds:GetServiceCapabilitiesResponse>")

    if action == "GetRelayOutputs":
        return soap_envelope("<tds:GetRelayOutputsResponse/>")

    if action == "GetNTP":
        return soap_envelope(
            "<tds:GetNTPResponse><tds:NTPInformation><tt:FromDHCP>true</tt:FromDHCP></tds:NTPInformation></tds:GetNTPResponse>"
        )

    if action == "SetNTP":
        return soap_envelope("<tds:SetNTPResponse/>")

    video_src_xml = (
        '<tt:VideoSourceConfiguration token="vsrc_0"><tt:Name>GC0308</tt:Name><tt:UseCount>1</tt:UseCount>'
        '<tt:SourceToken>vsrc_0</tt:SourceToken><tt:Bounds x="0" y="0" width="320" height="240"/></tt:VideoSourceConfiguration>'
    )
    audio_src_xml = (
        '<tt:AudioSourceConfiguration token="asrc_0"><tt:Name>ES7210</tt:Name><tt:UseCount>1</tt:UseCount>'
        "<tt:SourceToken>asrc_0</tt:SourceToken></tt:AudioSourceConfiguration>"
    )
    video_enc_xml = (
        '<tt:VideoEncoderConfiguration token="venc_0"><tt:Name>H264</tt:Name><tt:UseCount>1</tt:UseCount>'
        "<tt:Encoding>H264</tt:Encoding><tt:Resolution><tt:Width>320</tt:Width><tt:Height>240</tt:Height></tt:Resolution>"
        "<tt:Quality>80</tt:Quality><tt:RateControl><tt:FrameRateLimit>10</tt:FrameRateLimit>"
        "<tt:EncodingInterval>1</tt:EncodingInterval><tt:BitrateLimit>1024</tt:BitrateLimit></tt:RateControl>"
        "<tt:H264><tt:GovLength>30</tt:GovLength><tt:H264Profile>Main</tt:H264Profile></tt:H264>"
        "<tt:Multicast><tt:Address><tt:Type>IPv4</tt:Type><tt:IPv4Address>0.0.0.0</tt:IPv4Address></tt:Address><tt:Port>0</tt:Port><tt:TTL>0</tt:TTL><tt:AutoStart>false</tt:AutoStart></tt:Multicast>"
        "<tt:SessionTimeout>PT60S</tt:SessionTimeout>"
        "</tt:VideoEncoderConfiguration>"
    )
    audio_enc_xml = (
        '<tt:AudioEncoderConfiguration token="aenc_0"><tt:Name>AAC</tt:Name><tt:UseCount>1</tt:UseCount>'
        "<tt:Encoding>AAC</tt:Encoding><tt:Bitrate>32</tt:Bitrate><tt:SampleRate>16</tt:SampleRate>"
        "<tt:Multicast><tt:Address><tt:Type>IPv4</tt:Type><tt:IPv4Address>0.0.0.0</tt:IPv4Address></tt:Address><tt:Port>0</tt:Port><tt:TTL>0</tt:TTL><tt:AutoStart>false</tt:AutoStart></tt:Multicast>"
        "<tt:SessionTimeout>PT60S</tt:SessionTimeout>"
        "</tt:AudioEncoderConfiguration>"
    )
    ptz_cfg_xml = (
        '<tt:PTZConfiguration token="ptz_cfg_0"><tt:Name>StackChanPTZ</tt:Name><tt:UseCount>1</tt:UseCount>'
        "<tt:NodeToken>ptz_node_0</tt:NodeToken>"
        "<tt:DefaultAbsolutePantTiltPositionSpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace</tt:DefaultAbsolutePantTiltPositionSpace>"
        "<tt:DefaultRelativePanTiltTranslationSpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/TranslationGenericSpace</tt:DefaultRelativePanTiltTranslationSpace>"
        "<tt:DefaultContinuousPanTiltVelocitySpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:DefaultContinuousPanTiltVelocitySpace>"
        "<tt:DefaultPTZSpeed><tt:PanTilt x=\"0.5\" y=\"0.5\"/></tt:DefaultPTZSpeed>"
        "<tt:DefaultPTZTimeout>PT5S</tt:DefaultPTZTimeout>"
        "<tt:PanTiltLimits><tt:Range><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace</tt:URI>"
        "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
        "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:Range></tt:PanTiltLimits>"
        "</tt:PTZConfiguration>"
    )

    if action == "GetProfiles":
        return soap_envelope(
            "<trt:GetProfilesResponse>"
            '<trt:Profiles token="profile_main" fixed="true">'
            "<tt:Name>StackChanMain</tt:Name>"
            '<tt:VideoSourceConfiguration token="vsrc_0"><tt:Name>GC0308</tt:Name><tt:UseCount>1</tt:UseCount>'
            '<tt:SourceToken>vsrc_0</tt:SourceToken><tt:Bounds x="0" y="0" width="320" height="240"/></tt:VideoSourceConfiguration>'
            '<tt:AudioSourceConfiguration token="asrc_0"><tt:Name>ES7210</tt:Name><tt:UseCount>1</tt:UseCount>'
            "<tt:SourceToken>asrc_0</tt:SourceToken></tt:AudioSourceConfiguration>"
            f"{video_enc_xml}{audio_enc_xml}{ptz_cfg_xml}"
            "</trt:Profiles>"
            "</trt:GetProfilesResponse>"
        )

    if action == "GetProfile":
        return soap_envelope(
            "<trt:GetProfileResponse>"
            '<trt:Profile token="profile_main" fixed="true">'
            "<tt:Name>StackChanMain</tt:Name>"
            '<tt:VideoSourceConfiguration token="vsrc_0"><tt:Name>GC0308</tt:Name><tt:UseCount>1</tt:UseCount>'
            '<tt:SourceToken>vsrc_0</tt:SourceToken><tt:Bounds x="0" y="0" width="320" height="240"/></tt:VideoSourceConfiguration>'
            '<tt:AudioSourceConfiguration token="asrc_0"><tt:Name>ES7210</tt:Name><tt:UseCount>1</tt:UseCount>'
            "<tt:SourceToken>asrc_0</tt:SourceToken></tt:AudioSourceConfiguration>"
            f"{video_enc_xml}{audio_enc_xml}{ptz_cfg_xml}"
            "</trt:Profile>"
            "</trt:GetProfileResponse>"
        )

    if action == "GetVideoSources":
        return soap_envelope(
            "<trt:GetVideoSourcesResponse>"
            '<trt:VideoSources token="vsrc_0"><tt:Framerate>10</tt:Framerate>'
            "<tt:Resolution><tt:Width>320</tt:Width><tt:Height>240</tt:Height></tt:Resolution></trt:VideoSources>"
            "</trt:GetVideoSourcesResponse>"
        )

    if action == "GetVideoSourceConfigurations":
        return soap_envelope(
            "<trt:GetVideoSourceConfigurationsResponse>"
            + video_src_xml.replace("tt:VideoSourceConfiguration", "trt:Configurations")
            + "</trt:GetVideoSourceConfigurationsResponse>"
        )

    if action == "GetVideoSourceConfiguration":
        return soap_envelope(
            "<trt:GetVideoSourceConfigurationResponse>"
            + video_src_xml.replace("tt:VideoSourceConfiguration", "trt:Configuration")
            + "</trt:GetVideoSourceConfigurationResponse>"
        )

    if action == "GetAudioSourceConfigurations":
        return soap_envelope(
            "<trt:GetAudioSourceConfigurationsResponse>"
            + audio_src_xml.replace("tt:AudioSourceConfiguration", "trt:Configurations")
            + "</trt:GetAudioSourceConfigurationsResponse>"
        )

    if action == "GetAudioSourceConfiguration":
        return soap_envelope(
            "<trt:GetAudioSourceConfigurationResponse>"
            + audio_src_xml.replace("tt:AudioSourceConfiguration", "trt:Configuration")
            + "</trt:GetAudioSourceConfigurationResponse>"
        )

    if action == "GetVideoSourceConfigurationOptions":
        return soap_envelope(
            "<trt:GetVideoSourceConfigurationOptionsResponse><trt:Options>"
            "<tt:BoundsRange>"
            "<tt:XRange><tt:Min>0</tt:Min><tt:Max>0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>0</tt:Min><tt:Max>0</tt:Max></tt:YRange>"
            "<tt:WidthRange><tt:Min>320</tt:Min><tt:Max>320</tt:Max></tt:WidthRange>"
            "<tt:HeightRange><tt:Min>240</tt:Min><tt:Max>240</tt:Max></tt:HeightRange>"
            "</tt:BoundsRange>"
            "<tt:VideoSourceTokensAvailable>vsrc_0</tt:VideoSourceTokensAvailable>"
            "</trt:Options></trt:GetVideoSourceConfigurationOptionsResponse>"
        )

    if action == "CreateProfile":
        req_token = "profile_main"
        req_name = "StackChanMain"
        if action_elem is not None:
            for child in action_elem:
                tag = child.tag.split("}")[-1]
                if tag == "Token" and child.text:
                    req_token = child.text.strip()
                elif tag == "Name" and child.text:
                    req_name = child.text.strip()
        return soap_envelope(
            "<trt:CreateProfileResponse>"
            f'<trt:Profile token="{req_token}" fixed="false">'
            f"<tt:Name>{req_name}</tt:Name>"
            f"{video_src_xml}{audio_src_xml}{video_enc_xml}{audio_enc_xml}{ptz_cfg_xml}"
            "</trt:Profile>"
            "</trt:CreateProfileResponse>"
        )

    if action in (
        "DeleteProfile",
        "AddVideoSourceConfiguration",
        "AddVideoEncoderConfiguration",
        "AddAudioSourceConfiguration",
        "AddAudioEncoderConfiguration",
        "AddPTZConfiguration",
        "SetVideoEncoderConfiguration",
        "SetAudioEncoderConfiguration",
        "SetConfiguration",
    ):
        ns = "tptz" if action == "SetConfiguration" else "trt"
        return soap_envelope(f"<{ns}:{action}Response/>")

    if action == "GetAudioSources":
        return soap_envelope(
            "<trt:GetAudioSourcesResponse>"
            '<trt:AudioSources token="asrc_0"><tt:Channels>1</tt:Channels></trt:AudioSources>'
            "</trt:GetAudioSourcesResponse>"
        )

    if action == "GetVideoEncoderConfigurations":
        return soap_envelope(
            "<trt:GetVideoEncoderConfigurationsResponse>"
            + video_enc_xml.replace("tt:VideoEncoderConfiguration", "trt:Configurations")
            + "</trt:GetVideoEncoderConfigurationsResponse>"
        )

    if action == "GetVideoEncoderConfiguration":
        return soap_envelope(
            "<trt:GetVideoEncoderConfigurationResponse>"
            + video_enc_xml.replace("tt:VideoEncoderConfiguration", "trt:Configuration")
            + "</trt:GetVideoEncoderConfigurationResponse>"
        )

    if action == "GetVideoEncoderConfigurationOptions":
        return soap_envelope(
            "<trt:GetVideoEncoderConfigurationOptionsResponse><trt:Options>"
            "<tt:QualityRange><tt:Min>1</tt:Min><tt:Max>100</tt:Max></tt:QualityRange>"
            "<tt:H264>"
            "<tt:ResolutionsAvailable><tt:Width>320</tt:Width><tt:Height>240</tt:Height></tt:ResolutionsAvailable>"
            "<tt:GovLengthRange><tt:Min>10</tt:Min><tt:Max>60</tt:Max></tt:GovLengthRange>"
            "<tt:FrameRateRange><tt:Min>5</tt:Min><tt:Max>15</tt:Max></tt:FrameRateRange>"
            "<tt:EncodingIntervalRange><tt:Min>1</tt:Min><tt:Max>1</tt:Max></tt:EncodingIntervalRange>"
            "<tt:H264ProfilesSupported>Baseline</tt:H264ProfilesSupported>"
            "<tt:H264ProfilesSupported>Main</tt:H264ProfilesSupported>"
            "</tt:H264>"
            "</trt:Options></trt:GetVideoEncoderConfigurationOptionsResponse>"
        )

    if action == "GetAudioEncoderConfigurations":
        return soap_envelope(
            "<trt:GetAudioEncoderConfigurationsResponse>"
            + audio_enc_xml.replace("tt:AudioEncoderConfiguration", "trt:Configurations")
            + "</trt:GetAudioEncoderConfigurationsResponse>"
        )

    if action == "GetAudioEncoderConfiguration":
        return soap_envelope(
            "<trt:GetAudioEncoderConfigurationResponse>"
            + audio_enc_xml.replace("tt:AudioEncoderConfiguration", "trt:Configuration")
            + "</trt:GetAudioEncoderConfigurationResponse>"
        )

    if action == "GetAudioEncoderConfigurationOptions":
        return soap_envelope(
            "<trt:GetAudioEncoderConfigurationOptionsResponse><trt:Options>"
            "<tt:Options><tt:Encoding>AAC</tt:Encoding>"
            "<tt:BitrateList><tt:Items>32</tt:Items></tt:BitrateList>"
            "<tt:SampleRateList><tt:Items>16</tt:Items></tt:SampleRateList></tt:Options>"
            "</trt:Options></trt:GetAudioEncoderConfigurationOptionsResponse>"
        )

    if action == "GetStreamUri":
        return soap_envelope(
            "<trt:GetStreamUriResponse><trt:MediaUri>"
            f"<tt:Uri>{rtsp_uri}</tt:Uri>"
            "<tt:InvalidAfterConnect>false</tt:InvalidAfterConnect>"
            "<tt:InvalidAfterReboot>false</tt:InvalidAfterReboot>"
            "<tt:Timeout>PT60S</tt:Timeout>"
            "</trt:MediaUri></trt:GetStreamUriResponse>"
        )

    if action == "GetSnapshotUri":
        return soap_envelope(
            "<trt:GetSnapshotUriResponse><trt:MediaUri>"
            f"<tt:Uri>{snap_uri}</tt:Uri>"
            "<tt:InvalidAfterConnect>false</tt:InvalidAfterConnect>"
            "<tt:InvalidAfterReboot>false</tt:InvalidAfterReboot>"
            "<tt:Timeout>PT10S</tt:Timeout>"
            "</trt:MediaUri></trt:GetSnapshotUriResponse>"
        )

    if action in ("GetNodes", "GetNode"):
        node_xml = (
            '<tptz:PTZNode token="ptz_node_0" FixedHomePosition="true">'
            "<tt:Name>StackChanNode</tt:Name>"
            "<tt:SupportedPTZSpaces>"
            "<tt:AbsolutePanTiltPositionSpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace</tt:URI>"
            "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:AbsolutePanTiltPositionSpace>"
            "<tt:RelativePanTiltTranslationSpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/TranslationGenericSpace</tt:URI>"
            "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:RelativePanTiltTranslationSpace>"
            "<tt:ContinuousPanTiltVelocitySpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:URI>"
            "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:ContinuousPanTiltVelocitySpace>"
            "</tt:SupportedPTZSpaces>"
            "<tt:MaximumNumberOfPresets>0</tt:MaximumNumberOfPresets>"
            "<tt:HomeSupported>true</tt:HomeSupported>"
            "</tptz:PTZNode>"
        )
        if action == "GetNodes":
            return soap_envelope(f"<tptz:GetNodesResponse>{node_xml}</tptz:GetNodesResponse>")
        return soap_envelope(f"<tptz:GetNodeResponse>{node_xml}</tptz:GetNodeResponse>")

    if action in ("GetConfigurations", "GetConfiguration"):
        if action == "GetConfigurations":
            return soap_envelope(
                "<tptz:GetConfigurationsResponse>"
                + ptz_cfg_xml.replace("tt:PTZConfiguration", "tptz:PTZConfiguration")
                + "</tptz:GetConfigurationsResponse>"
            )
        return soap_envelope(
            "<tptz:GetConfigurationResponse>"
            + ptz_cfg_xml.replace("tt:PTZConfiguration", "tptz:PTZConfiguration")
            + "</tptz:GetConfigurationResponse>"
        )

    if action == "GetConfigurationOptions":
        return soap_envelope(
            "<tptz:GetConfigurationOptionsResponse><tptz:PTZConfigurationOptions>"
            "<tt:Spaces>"
            "<tt:AbsolutePanTiltPositionSpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace</tt:URI>"
            "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:AbsolutePanTiltPositionSpace>"
            "<tt:RelativePanTiltTranslationSpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/TranslationGenericSpace</tt:URI>"
            "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:RelativePanTiltTranslationSpace>"
            "<tt:ContinuousPanTiltVelocitySpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:URI>"
            "<tt:XRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:XRange>"
            "<tt:YRange><tt:Min>-1.0</tt:Min><tt:Max>1.0</tt:Max></tt:YRange></tt:ContinuousPanTiltVelocitySpace>"
            "</tt:Spaces>"
            "<tt:PTZTimeout><tt:Min>PT1S</tt:Min><tt:Max>PT10S</tt:Max></tt:PTZTimeout>"
            "</tptz:PTZConfigurationOptions></tptz:GetConfigurationOptionsResponse>"
        )

    if action == "GotoHomePosition":
        stop_continuous_ptz()
        refresh_manual_ptz_hold(reason="onvif_GotoHomePosition")
        client = get_http_client()
        hx, hy = await fetch_core_home_pos(client)
        await send_core_ptz(client, "manual_ptz", "absolute", hx, hy, 400)
        return soap_envelope("<tptz:GotoHomePositionResponse/>")

    if action == "GetPresets":
        return soap_envelope("<tptz:GetPresetsResponse/>")

    if action == "ContinuousMove":
        global continuous_ptz_task
        stop_continuous_ptz()
        refresh_manual_ptz_hold(reason="onvif_ContinuousMove")
        if action_elem is not None:
            vx, vy = parse_ptz_xy(action_elem, "PanTilt")
            if abs(vx) > 0.01 or abs(vy) > 0.01:
                continuous_ptz_task = asyncio.create_task(continuous_ptz_loop(vx, vy))
        return soap_envelope("<tptz:ContinuousMoveResponse/>")

    if action == "Stop":
        stop_continuous_ptz()
        refresh_manual_ptz_hold(reason="onvif_Stop")
        return soap_envelope("<tptz:StopResponse/>")

    if action in ("RelativeMove", "AbsoluteMove"):
        stop_continuous_ptz()
        refresh_manual_ptz_hold(reason=f"onvif_{action}")
        pan_val, tilt_val = 0, 0
        mode = "relative"
        if action == "RelativeMove" and action_elem is not None:
            dx, dy = parse_ptz_xy(action_elem, "PanTilt")
            pan_val = int(round(-dx * PTZ_PAN_STEP_DEG))
            tilt_val = int(round(-dy * PTZ_TILT_STEP_DEG))
            mode = "relative"
        elif action == "AbsoluteMove" and action_elem is not None:
            ax, ay = parse_ptz_xy(action_elem, "PanTilt")
            # Map ONVIF [-1..+1] to servo degree range (inverted X for M5_SCS Pan)
            pan_val = int(round((1.0 - ax) * 90.0))
            tilt_val = int(round(90.0 - ay * 30.0))
            mode = "absolute"

        client = get_http_client()
        await send_core_ptz(client, "manual_ptz", mode, pan_val, tilt_val, 350)

        return soap_envelope(f"<tptz:{action}Response/>")

    if action == "GetStatus":
        return soap_envelope(
            "<tptz:GetStatusResponse><tptz:PTZStatus>"
            '<tt:Position><tt:PanTilt x="0.0" y="0.0"/></tt:Position>'
            "<tt:MoveStatus><tt:PanTilt>IDLE</tt:PanTilt></tt:MoveStatus>"
            "</tptz:PTZStatus></tptz:GetStatusResponse>"
        )

    logger.warning("[ONVIF] Unhandled SOAP action: %s", action)
    return soap_envelope(f"<tds:{action or 'Unknown'}Response/>")
