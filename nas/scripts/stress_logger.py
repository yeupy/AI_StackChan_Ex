#!/usr/bin/env python3
"""
Phase 1 CCTV Stress-Test Telemetry Collector & Evaluator.

Polls CoreS3 (/api/cctv/metrics) and go2rtc (/api/streams) every 1s for the
configured duration (default 30 min), writes CSV + JSON summary, and evaluates
the Phase 1 pass criteria:
  - Frame drop rate <= 5.0%
  - Wi-Fi reconnects == 0
  - PSRAM allocation failures == 0
  - RTSP Connection Lost == 0
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 3.0) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def suggest_fallback(fps: int, quality: int, resolution: str = "qvga") -> str:
    if fps > 10:
        return f"Step 1: Lower FPS {fps} -> 10 (keep Q={quality}, res={resolution})"
    if fps > 8:
        return f"Step 1: Lower FPS {fps} -> 8 (keep Q={quality}, res={resolution})"
    if quality > 75:
        return f"Step 2: Lower JPEG quality {quality} -> 75 (keep FPS={fps}, res={resolution})"
    if quality > 65:
        return f"Step 2: Lower JPEG quality {quality} -> 65 (keep FPS={fps}, res={resolution})"
    return "Already at lowest fallback tier (320x240 QVGA, Q=65, 8 FPS); inspect Wi-Fi RSSI / RF interference / power."


def build_stream_config_payload(fps: int, quality: int) -> dict:
    """Build /api/cctv/stream_config payload without runtime resolution change."""
    return {"fps": fps, "quality": quality}


def main() -> int:
    parser = argparse.ArgumentParser(description="StackChan Phase 1 CCTV Stress Test Logger")
    parser.add_argument("--cores3-ip", default="192.168.0.12", help="CoreS3 IP or WAN host")
    parser.add_argument("--cores3-port", type=int, default=80, help="CoreS3 HTTP API port (80 or forwarded port)")
    parser.add_argument("--go2rtc-url", default="http://127.0.0.1:1984", help="go2rtc API base URL")
    parser.add_argument("--duration-min", type=float, default=30.0, help="Test duration in minutes (15..30)")
    parser.add_argument("--fps", type=int, default=10, help="Target FPS to configure before test (8, 10, 12)")
    parser.add_argument("--quality", type=int, default=80, help="JPEG quality (65..85)")
    parser.add_argument(
        "--resolution",
        default="qvga",
        choices=["qvga"],
        help="Fixed firmware resolution tag for log naming (runtime resolution change is disabled)",
    )
    parser.add_argument("--out-dir", default="./logs", help="Output directory for CSV/JSON logs")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"stress_{args.resolution}_q{args.quality}_fps{args.fps}_{ts_tag}.csv"
    summary_path = out_dir / f"stress_{args.resolution}_q{args.quality}_fps{args.fps}_{ts_tag}_summary.json"

    cores3_base = f"http://{args.cores3_ip}:{args.cores3_port}"

    # 1. Configure CoreS3 stream parameters (FPS/quality only; no runtime resolution change) & reset counters
    print(f"[INIT] Setting CoreS3 stream config: {args.resolution} (fixed), Q={args.quality}, FPS={args.fps}")
    http_json(
        f"{cores3_base}/api/cctv/stream_config",
        method="POST",
        payload=build_stream_config_payload(args.fps, args.quality),
    )
    http_json(f"{cores3_base}/api/cctv/metrics/reset", method="POST", payload={})

    duration_sec = int(args.duration_min * 60)
    print(f"[RUN] Logging for {duration_sec}s -> {csv_path}")

    rtsp_lost_count = 0
    prev_rtsp_active: bool | None = None
    poll_errors = 0
    last_metrics: dict = {}

    fieldnames = [
        "iso_time",
        "elapsed_sec",
        "target_fps",
        "actual_fps",
        "frames_sent",
        "frames_dropped",
        "drop_rate_pct",
        "jpeg_encode_ms_avg",
        "jpeg_encode_ms_max",
        "http_send_ms_avg",
        "tx_slow_frames",
        "last_jpeg_bytes",
        "audio_chunks_sent",
        "psram_free",
        "psram_min_free",
        "psram_alloc_fails",
        "wifi_rssi",
        "wifi_channel",
        "wifi_disconnects",
        "wifi_reconnects",
        "wifi_last_disc_reason",
        "wifi_total_disc_events",
        "reset_reason",
        "batt_pct",
        "batt_mv",
        "vbus_mv",
        "charging",
        "mjpeg_streaming",
        "audio_streaming",
        "mjpeg_disconnects",
        "audio_disconnects",
        "lcd_on",
        "go2rtc_rtsp_active",
        "rtsp_lost_count",
    ]

    t_start = time.monotonic()
    with csv_path.open("w", newline="", encoding="utf-8") as fp:
        writer = csv.DictWriter(fp, fieldnames=fieldnames)
        writer.writeheader()

        while True:
            elapsed = time.monotonic() - t_start
            if elapsed >= duration_sec:
                break

            try:
                m = http_json(f"{cores3_base}/api/cctv/metrics", timeout=3.0)
                last_metrics = m
            except Exception as exc:
                poll_errors += 1
                print(f"[WARN] CoreS3 metrics poll failed ({poll_errors}): {exc}", file=sys.stderr)
                time.sleep(1.0)
                continue

            rtsp_active = False
            try:
                streams = http_json(f"{args.go2rtc_url}/api/streams", timeout=2.0)
                st = streams.get("stackchan", {})
                producers = st.get("producers") or []
                rtsp_active = len(producers) > 0
            except Exception:
                rtsp_active = False

            if prev_rtsp_active is True and not rtsp_active:
                rtsp_lost_count += 1
                print(f"[ALERT] go2rtc stream connection lost at {elapsed:.1f}s (count={rtsp_lost_count})")
            prev_rtsp_active = rtsp_active

            s = m.get("stream", {})
            sys_m = m.get("system", {})
            inter = m.get("interaction", {})

            row = {
                "iso_time": datetime.datetime.now().isoformat(timespec="seconds"),
                "elapsed_sec": round(elapsed, 1),
                "target_fps": s.get("target_fps"),
                "actual_fps": round(float(s.get("actual_fps", 0.0)), 2),
                "frames_sent": s.get("frames_sent"),
                "frames_dropped": s.get("frames_dropped"),
                "drop_rate_pct": round(float(s.get("drop_rate_pct", 0.0)), 2),
                "jpeg_encode_ms_avg": round(float(s.get("jpeg_encode_ms_avg", 0.0)), 2),
                "jpeg_encode_ms_max": s.get("jpeg_encode_ms_max"),
                "http_send_ms_avg": round(float(s.get("http_send_ms_avg", 0.0)), 2),
                "tx_slow_frames": s.get("tx_slow_frames"),
                "last_jpeg_bytes": s.get("last_jpeg_bytes"),
                "audio_chunks_sent": s.get("audio_chunks_sent"),
                "psram_free": sys_m.get("psram_free"),
                "psram_min_free": sys_m.get("psram_min_free"),
                "psram_alloc_fails": sys_m.get("psram_alloc_fails"),
                "wifi_rssi": sys_m.get("wifi_rssi"),
                "wifi_channel": sys_m.get("wifi_channel"),
                "wifi_disconnects": sys_m.get("wifi_disconnects"),
                "wifi_reconnects": sys_m.get("wifi_reconnects"),
                "wifi_last_disc_reason": sys_m.get("wifi_last_disc_reason"),
                "wifi_total_disc_events": sys_m.get("wifi_total_disc_events"),
                "reset_reason": sys_m.get("reset_reason"),
                "batt_pct": sys_m.get("batt_pct"),
                "batt_mv": sys_m.get("batt_mv"),
                "vbus_mv": sys_m.get("vbus_mv"),
                "charging": sys_m.get("charging"),
                "mjpeg_streaming": s.get("mjpeg_streaming"),
                "audio_streaming": s.get("audio_streaming"),
                "mjpeg_disconnects": s.get("mjpeg_disconnects"),
                "audio_disconnects": s.get("audio_disconnects"),
                "lcd_on": inter.get("lcd_on"),
                "go2rtc_rtsp_active": rtsp_active,
                "rtsp_lost_count": rtsp_lost_count,
            }
            writer.writerow(row)
            fp.flush()

            if int(elapsed) % 30 == 0:
                print(
                    f"[{int(elapsed):4d}s] fps={row['actual_fps']}/{row['target_fps']} "
                    f"drop={row['drop_rate_pct']}% enc={row['jpeg_encode_ms_avg']}ms "
                    f"rssi={row['wifi_rssi']} psram_min={row['psram_min_free']} "
                    f"wifi_re={row['wifi_reconnects']} rtsp_lost={rtsp_lost_count}"
                )

            time.sleep(1.0)

    s = last_metrics.get("stream", {})
    sys_m = last_metrics.get("system", {})
    drop_rate = float(s.get("drop_rate_pct", 100.0))
    wifi_re = int(sys_m.get("wifi_reconnects", 0)) + int(sys_m.get("wifi_disconnects", 0))
    psram_fails = int(sys_m.get("psram_alloc_fails", 0))
    total_rtsp_lost = rtsp_lost_count + int(s.get("mjpeg_disconnects", 0))

    passed = (
        drop_rate <= 5.0
        and wifi_re == 0
        and psram_fails == 0
        and total_rtsp_lost == 0
    )

    summary = {
        "profile": {"resolution": args.resolution, "quality": args.quality, "target_fps": args.fps},
        "duration_min": args.duration_min,
        "criteria": {
            "drop_rate_pct_le_5": drop_rate <= 5.0,
            "wifi_reconnects_eq_0": wifi_re == 0,
            "psram_alloc_fails_eq_0": psram_fails == 0,
            "rtsp_connection_lost_eq_0": total_rtsp_lost == 0,
        },
        "observed": {
            "actual_fps": s.get("actual_fps"),
            "drop_rate_pct": drop_rate,
            "http_send_ms_avg": s.get("http_send_ms_avg"),
            "tx_slow_frames": s.get("tx_slow_frames"),
            "wifi_disconnects": sys_m.get("wifi_disconnects"),
            "wifi_reconnects": sys_m.get("wifi_reconnects"),
            "wifi_last_disc_reason": sys_m.get("wifi_last_disc_reason"),
            "wifi_total_disc_events": sys_m.get("wifi_total_disc_events"),
            "reset_reason": sys_m.get("reset_reason"),
            "batt_mv": sys_m.get("batt_mv"),
            "vbus_mv": sys_m.get("vbus_mv"),
            "psram_min_free": sys_m.get("psram_min_free"),
            "psram_alloc_fails": psram_fails,
            "rtsp_lost_count": rtsp_lost_count,
            "mjpeg_disconnects": s.get("mjpeg_disconnects"),
            "poll_errors": poll_errors,
        },
        "passed": passed,
        "next_action": "PASS - Adopt this profile or step up FPS" if passed else suggest_fallback(args.fps, args.quality, args.resolution),
    }

    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\n=== STRESS TEST SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
