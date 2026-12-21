# StackChan CCTV — 단위 테스트 설계서 (재구축용)

저장소를 처음부터 다시 시작할 때, 각 기능(`F00`~`F14`)을 구현하면서 **실장비 없이 PC에서 즉시 회귀 검증**할 수 있도록 설계한 단위 테스트 명세입니다.

> [!IMPORTANT]
> **설계 원칙**
> 1. **비즈니스 로직과 하드웨어/네트워크 I/O를 분리**한다. (순수 함수/상태머신은 Mock 없이 테스트)
> 2. **단위 테스트는 1~2초 내 완료**되어야 하며, CoreS3·NAS·공유기 연결 없이 실행 가능해야 한다.
> 3. **Windows 개발 PC 호환**: `cv2` 네이티브 DLL이 없는 호스트에서도 API/ONVIF/상태머신 테스트는 정상 통과하고, OpenCV 테스트만 `skipif` 또는 Linux/Docker 컨테이너에서 실행한다.

---

## 1. 테스트 레이어 및 디렉토리 구조

```text
AI_StackChan_Ex/
├── firmware/
│   ├── lib/cctv_logic/           # 하드웨어 무의존 순수 C++ 로직 (상태머신, 클램프, 타이머)
│   └── test/
│       ├── test_stream_config/   # F00: FPS/Quality 검증, 해상도 변경 거부
│       ├── test_pet_interaction/ # F03: IMU 2탭 판정, 2초 토크 홀드, 10초 Happy 복귀
│       ├── test_lcd_state/       # F04: off/motion/face/always 상태 전이
│       ├── test_ptz_arbiter/     # F06/F07: 서보 리밋 클램프, 10초 수동 홀드, 우선순위 중재
│       └── test_diag_ringbuf/    # F13: disconnect reason 8개 링버퍼
└── nas/
    ├── bridge/tests/
    │   ├── conftest.py           # SETTINGS_PATH 격리, CoreS3/go2rtc HTTP Mock, cv2 폴백
    │   ├── test_settings.py      # F01/F04/F11: 설정 로드/저장/클램프/Reset
    │   ├── test_onvif.py         # F02/F06: SOAP 액션 응답, 동적 Host XAddr/RTSP URI
    │   ├── test_vision.py        # F05: 모션 차분, 면적 임계, 얼굴 2프레임 확정, 서보 마스크
    │   ├── test_tracking.py      # F07: 데드존, Pan 반전, hybrid 3초 락, 홈 자동 복귀
    │   ├── test_lost_search.py   # F08: 이탈 외곽 % 판정, 탐색 시퀀스, 재발견/PTZ 중단
    │   ├── test_boredom.py       # F09: 홈 완료+idle 조건, 랜덤 간격, LCD off 예외
    │   ├── test_control_ui.py    # F11: HTML 섹션 검증, 폐기 UI(Wi-Fi 스캔/전환) 미포함 검증
    │   └── test_stress_logger.py # F14: 해상도 키 제외, 합격/불합격 판정, 폴백 단계 제안
    └── bridge/requirements-dev.txt
```

| 대상 | 테스트 러너 | 실행 명령 | 실행 환경 |
|---|---|---|---|
| **CoreS3 순수 로직** | PlatformIO Unity (`native`) | `pio test -e native` | 개발 PC (하드웨어 불필요) |
| **CoreS3 빌드 회귀** | PlatformIO | `pio run -e m5stack-cores3-cctv` + `pio run -e m5stack-cores3` | 개발 PC |
| **NAS Bridge + 로거** | `pytest` | `pytest -v nas/bridge/tests` | 개발 PC / Docker |

---

## 2. 기능별 단위 테스트 케이스 매트릭스

### 2.1 CoreS3 펌웨어 (`firmware/test/`, `pio test -e native`)

| 기능 | 테스트 스위트 | 테스트 케이스 | 입력 (Arrange) | 기대 결과 (Assert) |
|---|---|---|---|---|
| **F00** | `test_stream_config` | 정상 FPS/Quality 변경 | `{fps: 10, quality: 80}` | 적용 성공 (`ok=true`) |
| **F00** | `test_stream_config` | 범위 초과 클램프/거부 | `{fps: 99, quality: 5}` | 허용 범위로 클램프 또는 `400` 거부 |
| **F00** | `test_stream_config` | **런타임 해상도 변경 거부** | `{resolution: "vga"}` | 거부(`rejected`), 기존 QVGA 유지 |
| **F03** | `test_pet_interaction` | IMU 2회 탭 감지 | 1.2초 내 `0.5g` 임펄스 2회 | `pet_triggered == true`, `expr=happy`, `torque_hold=2000ms` |
| **F03** | `test_pet_interaction` | 서보 이동 중/직후 300ms IMU 무시 | 서보 이동 후 `200ms` 시점 `0.8g` | `pet_triggered == false` (자기 진동 오탐 방지) |
| **F03** | `test_pet_interaction` | 10초 경과 후 복귀 | 쓰다듬기 후 `10000ms` 경과 (얼굴 없음) | `expr=neutral`, `lcd_on=false` |
| **F04** | `test_lcd_state` | `off` 모드 원격 이벤트 무시 | `mode=off`, `face_detected=true` | `lcd_on=false` (원격 무시) |
| **F04** | `test_lcd_state` | `off` 모드 로컬 쓰다듬기 허용 | `mode=off`, `pet_triggered=true` | `lcd_on=true`, `expr=happy` |
| **F04** | `test_lcd_state` | `face` 모드 모션 무시 / 얼굴 점등 | `mode=face`, `motion=true, face=false` → `face=true` | 모션 시 OFF 유지, 얼굴 시 ON + `happy` |
| **F04** | `test_lcd_state` | `always` 모드 타임아웃 무시 | `mode=always`, 60초 무감지 | `lcd_on=true` 유지 |
| **F06** | `test_ptz_arbiter` | 서보 상·하한 클램프 | `M5_SCS` (`X:0~300, Y:0~122`), 목표 `(-10, 150)` | `(0, 122)`로 클램프 |
| **F06** | `test_ptz_arbiter` | `M5_SCS` Pan 부호 반전 | `relative pan=+10` | 실제 목표 `X = cur_x - 10` |
| **F13** | `test_diag_ringbuf` | 끊김 사유 8개 링버퍼 | reason 10회 기록 (`200, 201, ...`) | 최근 8개만 FIFO 유지, `total_disc_events == 10` |

---

### 2.2 NAS Bridge (`nas/bridge/tests/`, `pytest`)

| 기능 | 테스트 파일 | 테스트 케이스 | 입력 (Arrange) | 기대 결과 (Assert) |
|---|---|---|---|---|
| **F01** | `test_settings.py` | 초기 기본값 로드 | `bridge_settings.json` 없음 | `DEFAULT_SETTINGS` 반환 |
| **F01** | `test_settings.py` | 설정 변경 영속화 및 재로드 | `POST /api/wake_mode`, `POST /api/tracking_mode` | JSON 파일 저장 후 `_load_settings()` 재로드 시 동일값 |
| **F01** | `test_settings.py` | 손상된 JSON 복구 | 깨진 JSON 파일 | 예외 없이 `DEFAULT_SETTINGS`로 폴백 |
| **F01** | `test_settings.py` | `POST /api/settings/reset` | 임의 변경 후 Reset 호출 | 모든 설정이 `DEFAULT_SETTINGS`로 복원 + 파일 갱신 |
| **F02** | `test_onvif.py` | 필수 Device/Media/PTZ 액션 응답 | `GetDeviceInformation`, `GetCapabilities`, `GetProfiles`, `GetStreamUri`, `GetNodes`, `GetConfigurations` | 모두 `200`, 유효한 SOAP Envelope XML |
| **F02** | `test_onvif.py` | **동적 Host 헤더 반영** | `Host: 10.0.0.5:8088`로 `GetCapabilities`, `GetStreamUri` | XAddr=`http://10.0.0.5:8088/onvif/...`, RTSP=`rtsp://10.0.0.5:8554/stackchan` |
| **F02** | `test_onvif.py` | 미구현 `Set*`/`Add*` 액션 | `<SetHostname/>`, `<SetNTP/>` | `200` + 빈 `<Set*Response/>` |
| **F05** | `test_vision.py` | 정지 프레임 모션 미감지 | 동일 프레임 2회 (`analyze_frame`) | `motion_detected=False` |
| **F05** | `test_vision.py` | 변화 프레임 모션 감지 | 사각형 이동 프레임 (`ratio >= 0.015`) | `motion_detected=True`, `motion_box`·`motion_center` 산출 |
| **F05** | `test_vision.py` | 얼굴 2프레임 연속 확정 | 1프레임 감지 → 2프레임 연속 감지 | 1프레임은 미확정, 2프레임에서 `face_confirmed=True` |
| **F05** | `test_vision.py` | 서보 PRE-MASK / 0.65s 억제 | 서보 이동 중 또는 종료 후 `0.4s` | `is_servo_busy() == True`, 감지 이벤트 미전송 |
| **F06** | `test_onvif.py` | 수동 PTZ 홀드 타이머 | `ContinuousMove` 또는 `POST /api/manual_ptz` | `ptz_hold_remaining() > 0` (약 10초) |
| **F06** | `test_onvif.py` | `Stop` / `GotoHomePosition` | `<Stop/>`, `<GotoHomePosition/>` | 연속 루프 즉시 중지 / 홈 `(162, 115)` 절대 이동 호출 |
| **F07** | `test_tracking.py` | 중앙 ±15% 데드존 | `cx = +0.10, cy = -0.10` | 서보 명령 미발생 (`0°`) |
| **F07** | `test_tracking.py` | 데드존 밖 비례 이동 + Pan 반전 | `cx = +0.40`, `invert_pan=False` vs `True` | `invert_pan=True` 시 `pan` 부호 반전 |
| **F07** | `test_tracking.py` | `hybrid` 얼굴 락 3초 유예 | 얼굴 감지 직후 모션만 다른 위치 발생 (`1.5s` 후) | 모션 점프 무시(얼굴 락 유지), `3.1s` 후 모션 전환 허용 |
| **F07** | `test_tracking.py` | 미감지 홈 자동 복귀 | `track_home_timeout_sec=30` 경과 | `duration_ms=1500`으로 홈 이동 1회 호출, `at_home_position=True` |
| **F08** | `test_lost_search.py` | 이탈 범위(외곽 20%) 판정 | 마지막 위치 `cx=0.35`(외곽 20% 안) vs `cx=0.10`(중앙) | `0.35`는 탐색 트리거, `0.10`은 트리거 안 함 |
| **F08** | `test_lost_search.py` | 탐색 중 재발견 시 즉시 취소 | 시퀀스 2단계 중 모션/얼굴 재감지 | `stop_lost_search()` 호출, 잔여 스텝 미실행 |
| **F09** | `test_boredom.py` | 발동 전제 조건 | `at_home_position=False` 또는 수동 홀드 중 | 심심이 sleepy / 두리번 모두 미발동 |
| **F09** | `test_boredom.py` | 랜덤 간격 범위 | `track_home_timeout_sec=30` | `_next_boredom_delay()`가 `30.0 ~ 60.0` 범위 |
| **F09** | `test_boredom.py` | 두리번 이동 후 재발동 제한 | 1회 랜덤 이동 직후 (`at_home_position=False`) | 홈 자동 복귀 완료 전까지 2차 랜덤 이동 금지 |
| **F11** | `test_control_ui.py` | 제어 UI 필수 요소 확인 | `GET /` | 5개 카드 제목, `Reset (기본값 복원)`, `재시작 (CoreS3)` 포함 |
| **F11** | `test_control_ui.py` | 폐기 기능 회귀 방지 | `GET /` | `감도 스캔`, `wifi_switch`, `2차 SSID` 문자열 미포함 |
| **F14** | `test_stress_logger.py` | 스트림 설정 페이로드 | `build_stream_config_payload(10, 80)` | `{"fps": 10, "quality": 80}` (`resolution` 키 없음) |
| **F14** | `test_stress_logger.py` | 합격/불합격 및 폴백 제안 | `drop=6.0%` 또는 `wifi_re=1` | `passed=False` + 단계별 폴백(`FPS↓ → Q↓`) 메시지 반환 |

---

## 3. 상태 충돌 매트릭스 (필수 단위 테스트)

이 프로젝트에서 실제 버그가 가장 많이 발생한 **우선순위 충돌 시나리오**입니다.

| 우선순위 | 진행 중 상태 | 새로 들어온 이벤트/명령 | 기대 동작 |
|---|---|---|---|
| 1 (최고) | **로컬 쓰다듬기 2초 토크 해제** (F03) | 수동 PTZ (F06) 또는 자동 트래킹 (F07) | **서보 명령 드롭** (기어 보호), 수동 PTZ 홀드 타이머만 갱신 |
| 2 | **수동 PTZ 10초 홀드** (F06) | 자동 트래킹 (F07) / 추가 탐색 (F08) / 심심이 (F09) | 자동 명령 **전부 차단** |
| 3 | **추가 탐색 진행 중** (F08) | 수동 PTZ (F06) 또는 대상 재발견 (F05) | 추가 탐색 **즉시 취소** 후 새 상태 전환 |
| 4 | **심심이 두리번 진행 중** (F09) | 모션/얼굴 감지 (F05) 또는 수동 PTZ (F06) | 심심이 **즉시 중단** 후 트래킹/수동 PTZ 전환 |
| 5 | **LCD `off` 모드** (F04) | 심심이 sleepy (F09) / 추가 탐색 표정 (F08) / 로컬 쓰다듬기 (F03) | sleepy·탐색 표정은 **생략**, 로컬 쓰다듬기만 **LCD ON + Happy** |

---

## 4. 재구축 시 리팩토링 포인트 (테스트 가능성 확보)

처음부터 다시 작성할 때 아래 3가지만 지켜도 단위 테스트 작성이 훨씬 쉬워집니다.

1. **`nas/bridge/app.py` 모듈 분리**:
   - 현재 2,000줄 단일 파일 대신 `settings.py`, `onvif.py`, `vision.py`, `tracker.py`(트래킹·탐색·심심이 상태머신), `ui.py`, `app.py`로 나누면 `cv2` 없이도 `settings`/`onvif`/`tracker`를 100% 독립 테스트 가능.
2. **시간 의존성 주입 (`now_fn=time.monotonic`)**:
   - 홀드 타이머(10초), 홈 복귀(30초), 탐색 지연(10초), 심심이 간격(30~60초)을 실제 `sleep` 없이 가상 시계로 즉시 테스트.
3. **CoreS3 순수 로직 분리 (`firmware/lib/cctv_logic/`)**:
   - Arduino/M5Unified 헤더를 포함하지 않는 순수 C++ 헤더로 상태머신·클램프·링버퍼를 분리해 `pio test -e native`로 PC에서 1초 만에 검증.
