# StackChan CCTV — 기능별 구현 프롬프트 모음

처음부터 다시 구축할 때 **필요한 기능만 골라** 순서대로 요청할 수 있도록 나눈 프롬프트 모음입니다.
각 프롬프트 앞에 **[공통 전제]** 블록을 붙여 사용하세요.

> [!IMPORTANT]
> 한 번에 **1개 기능만** 요청하고, 수용 기준을 실장비에서 확인한 뒤 다음 기능으로 넘어가세요.
> 오늘 문제의 상당수는 여러 기능을 동시에 바꾸면서 원인 추적이 어려워진 데서 생겼습니다.
> `init` 저장소에서 새로 시작할 때는 `.agents/rules/`(규칙 3종)를 먼저 복사해 두고, `F00` 검증 중에는 기존 NAS의 `stackchan-nas-bridge` 컨테이너를 잠시 중지해 간섭을 막으세요.

---

## 의존성 맵

```mermaid
flowchart TD
  F00["F00 CoreS3 CCTV 펌웨어 기반 + 스트리머"] --> F01["F01 NAS go2rtc + Bridge 골격"]
  F00 --> F03["F03 로컬 쓰다듬기 상호작용"]
  F00 --> F12["F12 부팅 화면 Wi-Fi 정보"]
  F00 --> F13["F13 진단 메트릭"]
  F01 --> F02["F02 ONVIF / Surveillance Station"]
  F01 --> F05["F05 모션/얼굴 감지"]
  F01 --> F11["F11 제어 웹 UI + 실시간 모니터"]
  F01 --> F14["F14 30분 스트레스 테스트"]
  F02 --> F06["F06 수동 PTZ"]
  F05 --> F04["F04 LCD 모드"]
  F05 --> F07["F07 자동 서보 트래킹"]
  F06 --> F07
  F07 --> F08["F08 대상 소실 추가 탐색"]
  F07 --> F09["F09 심심이 표현"]
  F00 --> F10["F10 아바타 얼굴 변경"]
```

| ID | 기능 | 필수 | 선행 기능 |
|---|---|---|---|
| F00 | CoreS3 CCTV 펌웨어 기반 + MJPEG/오디오 스트리머 | ✅ | - |
| F01 | NAS `go2rtc` + `nas-bridge` 골격 | ✅ | F00 |
| F02 | ONVIF (Synology Surveillance Station 연동) | 권장 | F01 |
| F03 | 로컬 쓰다듬기(터치/IMU) → Happy | 선택 | F00 |
| F04 | LCD 모드 (`off`/`motion`/`face`/`always`) | 선택 | F05 |
| F05 | NAS 모션/얼굴 감지 → CoreS3 이벤트 | 선택 | F01 |
| F06 | 수동 PTZ (ONVIF 연속 이동) | 선택 | F02 |
| F07 | 자동 서보 트래킹 (`motion`/`face`/`hybrid`) | 선택 | F05, F06 |
| F08 | 대상 소실 추가 탐색 | 선택 | F07 |
| F09 | 심심이 표현 (sleepy / 두리번) | 선택 | F07 |
| F10 | 아바타 얼굴 런타임 변경 | 선택 | F00 |
| F11 | 제어 웹 UI + 실시간 인식 모니터 | 권장 | F01 |
| F12 | 부팅 화면 SSID/RSSI/IP 표시 | 권장 | F00 |
| F13 | 진단 메트릭 (끊김 사유·리셋 사유·전원) | **강력 권장** | F00 |
| F14 | 30분 스트레스 테스트 로거 | 권장 | F01 |

---

## [공통 전제] — 모든 프롬프트 앞에 붙이기

```text
[공통 전제]
- 프로젝트: d:\repo\AI_StackChan_Ex (M5Stack CoreS3 + Takao Base, M5_SCS 서보)
- 펌웨어: PlatformIO, 신규 env `m5stack-cores3-cctv` (env:m5stack-cores3 확장, -DCCTV_IDLE_MODE).
  기존 다른 env는 동작이 바뀌면 안 된다.
- NAS: Synology DS718+ (Intel J3455, VA-API). 프로젝트 경로 /volume1/docker/stackchan-cctv/
- NAS 접속은 로컬 SSH 별칭 `nas`만 사용한다. 자격 증명·IP·비밀번호를 코드/문서/응답에 쓰지 않는다.
- CoreS3 주소·포트는 하드코딩하지 말고 환경변수/.env로 받는다 (CORES3_IP, CORES3_HTTP_PORT 등).
- 커밋/푸시/태그는 내가 명시적으로 요청할 때만 한다.
- 한 번에 이 기능 하나만 구현하고, 범위 밖 파일은 건드리지 않는다.
- 펌웨어 변경 시 `m5stack-cores3-cctv`와 기존 `m5stack-cores3` env를 모두 빌드해 회귀가 없음을 확인한다.
- `nas-bridge` 로직 변경 시 `nas/bridge/tests/`에 `pytest` 단위 테스트를 추가/실행해 통과시킨다.
- 완료 시: 변경 파일 목록, 빌드/테스트 결과, 실장비 검증 결과(수치)를 보고한다.

[반드시 지킬 기술 규칙 — 이전 시행착오]
1. Wi-Fi: 연결 직후와 스트리머 시작 시 `WiFi.setSleep(false)`를 반드시 호출한다 (모뎀 절전 시 송신 지연 수 초, 패킷 손실 60%+).
2. 스트리밍 중 `WiFi.scanNetworks()` 등 Wi-Fi 스캔 금지 (드라이버 정지/끊김 유발).
3. Avatar 일시정지에 `vTaskSuspend()` 사용 금지 → drawLoop 협력적 pause 플래그 사용 (SPI 데드락).
4. 런타임에 생성한 Face 객체는 `initSprites()`를 호출해야 화면이 그려진다.
5. I2C(M5.In_I2C, 카메라 SCCB, IMU, 전원 IC) 접근은 재귀 뮤텍스로 직렬화한다.
6. incbin(config.html/js) 수정 시 `.pio/build/<env>/src/WebAPI.cpp.o`를 지우고 빌드한다.
7. GC0308은 RGB565 캡처 후 소프트웨어 JPEG 인코딩이며, QVGA(320x240)/10FPS가 현실적 상한이다. 런타임 해상도 변경 금지.
8. 플래싱 실패(포트 사라짐/PermissionError) 시 Reset 길게 눌러 다운로드 모드 진입 후 `--before no_reset`으로 재시도.
```

---

## F00. CoreS3 CCTV 펌웨어 기반 + MJPEG/오디오 스트리머 (필수)

**목적**: CoreS3를 Wi-Fi IP 카메라로 만든다.

```text
[F00] CoreS3 CCTV 펌웨어 기반을 구현해라.

요구사항
1. platformio.ini에 env `m5stack-cores3-cctv` 추가 (extends m5stack-cores3, -DCCTV_IDLE_MODE, 웨이크워드/LLM/TTS/STT 비활성).
2. Robot/main.cpp에서 CCTV_IDLE_MODE일 때 LLM/TTS/STT/lipSync/servo 자동 태스크를 생성하지 않는다.
3. 단일 모드 `CctvIdleMod`(IDLE_CCTV) 추가: 지금은 아바타 Neutral 표시만. 플릭으로 모드 전환 금지.
4. `driver/CctvStreamer` 추가:
   - :81 `/stream/mjpeg` (multipart), `/snapshot.jpg`
   - :82 `/stream/audio` (16kHz 16bit mono WAV), `/stream/pcm`
   - esp_http_server 사용, 영상/오디오 서버 분리, 카메라 접근은 mutex.
   - 기본 QVGA, JPEG Q=80, 10 FPS. 프레임 루프는 매 반복 최소 5ms 양보.
5. `share/Mutex`에 재귀 I2C 뮤텍스(enterMutexI2C/exitMutexI2C) 추가, loop의 M5.update와 배터리 체크를 감싼다.
6. Wi-Fi 연결: persistent(false), mode STA, setSleep(false), 2회 재시도(12s/15s). 스트리머 begin()에서도 setSleep(false).
7. :80 `GET /api/cctv/metrics` (fps, drop, encode/send ms, tx_slow_frames, PSRAM, RSSI, 스트림 상태, 끊김 횟수),
   `POST /api/cctv/stream_config` (fps/quality만, 해상도 변경 거부).
8. `firmware/incbin/config.js`의 `M5_SCS` 기본값 설정:
   `Enable Takao Base=true`, `Pin X=7 / Y=6`, `Offset X=0 / Y=0`, `Center X=162 / Y=115`, `Lower X=0 / Y=0`, `Upper X=300 / Y=122`
   (수정 후 `.pio/build/m5stack-cores3-cctv/src/WebAPI.cpp.o` 삭제 후 빌드).

수용 기준
- PC 브라우저에서 http://<CORES3_IP>:81/stream/mjpeg 영상, :82/stream/audio 소리 확인
- `config.html`에서 `M5_SCS` 기본값(`Enable Takao Base=true`, `Center X=162/Y=115`, `Upper Limit X=300/Y=122`) 정상 반영 확인
- 공유기 근처(RSSI ≥ -60dBm) 5분간: actual_fps ≥ 9, drop ≤ 5%, http_send_ms_avg ≤ 30ms, ping 손실 0%
- **실사용 설치 위치(다른 방) 10분간**: ping 손실 ≤ 1%, http_send_ms_avg ≤ 50ms, wifi_reconnects = 0 (F13 적용 후 reset_reason/disconnect reason 함께 확인)
- **전원 조건 비교**: USB 5V 2A 전원 vs 배터리 단독 구동 시 5분간 재부팅/전압 강하 여부 확인
- **스트림 재접속 누수 확인**: `:81/stream/mjpeg`, `:82/stream/audio` 10회 반복 연결·해제 후 free PSRAM/Heap 감소 및 소켓 고갈 없음
- 다른 PlatformIO env(`m5stack-cores3`) 빌드 영향 없음
```

> [!WARNING]
> `WiFi.setSleep(false)` 누락이 오늘 "가까운데 느리다(전송 2,000ms+, 핑 손실 60%)" 문제의 직접 원인 중 하나였습니다.

---

## F01. NAS `go2rtc` + `nas-bridge` 골격 (필수)

```text
[F01] NAS 측 스택을 구현해라. (경로: nas/)

요구사항
1. docker-compose.yml: go2rtc(alexxit/go2rtc, host network, /dev/dri), nas-bridge(FastAPI, host network).
   - bridge는 ./bridge/app.py를 :ro 볼륨 마운트해 재빌드 없이 재시작만으로 반영되게 한다.
   - 설정은 .env(.env.example 제공): CORES3_IP, CORES3_HTTP_PORT, CORES3_VIDEO_PORT, CORES3_AUDIO_PORT, NAS_IP, BRIDGE_PORT.
2. go2rtc.yaml:
   - stackchan_raw_video: http://CORES3/stream/mjpeg
   - stackchan: ffmpeg VA-API H.264 + AAC 16kHz mono (RTSP :8554/stackchan)
   - stackchan_sw: libx264 폴백
3. nas-bridge app.py 골격: GET /health, 설정 영속화(/app/logs/bridge_settings.json), CoreS3 호출용 httpx 헬퍼.
4. 배포 절차 문서화: `scp -O` 로 nas에 복사 → Container Manager 또는 `ssh -t nas "sudo docker restart ..."`.

수용 기준
- rtsp://<NAS>:8554/stackchan 을 VLC로 재생 (영상+소리)
- go2rtc /api/frame.jpeg?src=stackchan_raw_video 응답 < 0.2s
- bridge /health 200 및 컨테이너 재시작 후 `bridge_settings.json` 값 유지
- **단절 복구**: CoreS3 재부팅 또는 Wi-Fi 일시 차단(30초) 후 `CoreS3 재연결 → go2rtc 스트림 복구 → bridge /health 정상화` 자동 복구 확인
- `pytest`: 설정 로드/저장/기본값 복원 단위 테스트 통과
```

> [!NOTE]
> 외부(WAN) 경유 시 공유기 포트포워딩은 **3개의 1:1 TCP 규칙**(8080→80, 8081→81, 8082→82)으로 만드세요. 범위 규칙은 내부 포트가 라운드로빈으로 섞입니다.

---

## F02. ONVIF — Synology Surveillance Station 연동

```text
[F02] nas-bridge에 ONVIF 디바이스 에뮬레이션을 추가해라.

요구사항
- POST /onvif/device_service, /onvif/media_service, /onvif/ptz_service (SOAP)
- Surveillance Station "ONVIF / All functions"가 요구하는 액션 전부 응답:
  GetSystemDateAndTime, GetDeviceInformation, GetCapabilities, GetServices, GetServiceCapabilities, GetScopes,
  GetNetworkInterfaces, GetNTP/SetNTP, GetRelayOutputs, GetProfiles/GetProfile, CreateProfile/DeleteProfile,
  Get(Video|Audio)Source(s), Get(Video|Audio)(Source|Encoder)Configuration(s) 단수/복수, *Options,
  GetStreamUri(RTSP :8554/stackchan), GetSnapshotUri, GetNodes/GetNode, GetConfigurations/GetConfiguration
- XAddr/RTSP URI는 요청 Host 헤더 기반으로 동적 생성
- 미구현 Set*/Add* 액션은 빈 성공 응답
- 최근 ONVIF 호출 50건을 /health에 노출(디버깅용)

수용 기준
- Surveillance Station에서 카메라 추가 → Test Connection 성공, Live View 영상+소리, 상태 "Normal" 10분 유지
- `pytest`: 필수 ONVIF SOAP 액션별 응답 XML 및 동적 Host XAddr/RTSP URI 생성 단위 테스트 통과
```

---

## F03. 로컬 쓰다듬기 상호작용

```text
[F03] CctvIdleMod에 로컬 쓰다듬기 상호작용을 추가해라.

요구사항
- 입력: 헤드 터치 센서(Si12T, 없으면 무시), LCD 터치, IMU 두드림(0.28~1.3g 임펄스 2회/1.2s).
- 반응: LCD ON + Happy, 10초 유지 후 Neutral / LCD OFF.
- 쓰다듬는 동안 2초 서보 토크 해제(기어 보호), 이 시간 동안 들어오는 모든 서보 명령은 드롭.
- 서보 이동 중/직후 300ms는 IMU 무시(자기 진동 오탐 방지).
- LCD OFF 시 avatar 협력적 pause → waitDisplay → sleep. vTaskSuspend 금지.

수용 기준
- 터치 시 1초 내 Happy, 10초 후 꺼짐. 1시간 방치 후에도 화면 멈춤 없음.
- **충돌 검증**: 쓰다듬기 직후 2초 토크 해제 구간에 `/api/cctv/ptz` 명령을 보내도 서보가 움직이지 않고 드롭됨.
```

---

## F04. LCD 모드

```text
[F04] LCD 동작 모드를 추가해라. (bridge 설정 + CoreS3 반영)

- 모드: off / motion(모션+얼굴) / face(얼굴만) / always
- LCD OFF 타임아웃(초) 설정, 기본 10초, 범위 3~300
- off 모드에서도 로컬 쓰다듬기는 동작
- 얼굴 감지 시 happy, 모션만이면 neutral 표정 이벤트 전송

수용 기준: 모드별로 해당 이벤트에서만 LCD가 켜지고 타임아웃 후 꺼짐
```

---

## F05. NAS 모션/얼굴 감지

```text
[F05] nas-bridge에 모션/얼굴 감지 루프를 추가해라.

- go2rtc /api/frame.jpeg 스냅샷을 DETECT_FPS(기본 1.5)로 가져와 OpenCV 처리
- 모션: 프레임 차분, 면적비 임계(MOTION_MIN_AREA_RATIO=0.015), 바운딩 박스 산출
- 얼굴: Haar cascade, FACE_CONFIRM_FRAMES=2 연속 시 확정
- CoreS3 POST /api/cctv/event {face_detected, motion_detected, expression, face_idle_timeout_sec}
- 서보 이동 중 + 이후 0.65s는 감지 일시정지(자기 움직임 오탐 방지)
- 감지 결과를 /health vision 필드로 노출

수용 기준: 손 흔들면 모션 이벤트, 얼굴 보이면 2프레임 내 face 이벤트, 서보 이동으로 인한 오탐 0
```

---

## F06. 수동 PTZ

```text
[F06] PTZ를 구현해라.

CoreS3
- POST /api/cctv/ptz {source, mode: relative|absolute|stop, pan, tilt, duration_ms}
- 서보 한계는 /config의 lower/upper limit로 클램프
- 수동 PTZ 수신 시 10초 수동 홀드(자동 트래킹 차단)

Bridge (ONVIF ptz_service)
- ContinuousMove: Stop 올 때까지 0.25s 주기 반복 이동 (마우스 누르고 있으면 계속 이동)
- RelativeMove, AbsoluteMove, Stop, GotoHomePosition(/config center로)
- M5_SCS는 Pan(X) 부호 반전

수용 기준
- Surveillance Station PTZ 패널에서 누르고 있으면 연속 이동, 방향 일치, 놓으면 즉시 정지
- **충돌 검증**: 수동 PTZ 후 10초 홀드 동안 자동 트래킹·추가 탐색·심심이 서보 명령이 개입하지 않음
```

---

## F07. 자동 서보 트래킹

```text
[F07] 자동 트래킹을 구현해라.

- 모드: off / motion / face / hybrid(모션 1차 → 얼굴 인식 시 얼굴 락, 3초 점프 방지 유예)
- 중앙 ±15% 데드존, Pan+Tilt 비례 이동
- "좌우(Pan) 추적 방향 반전" 옵션
- 미감지 시 홈 자동 복귀(기본 30초, 1500ms로 천천히, 홈=/config center)
- 수동 PTZ 홀드 중에는 자동 명령 금지
- 서보 명령 전 PRE-MASK로 감지 정지

수용 기준
- 사람이 화면 가장자리로 가면 따라가고, 사라지면 30초 후 천천히 홈 복귀. 자기 움직임으로 무한 추적 없음
- `pytest`: 중앙 ±15% 데드존, Pan 반전, PRE-MASK 구간 감지 억제, 홈 복귀 타이머 단위 테스트 통과
```

---

## F08. 대상 소실 추가 탐색

```text
[F08] 추적 대상 소실 시 추가 탐색 시퀀스를 구현해라.

- 트리거: 미감지 lost_search_delay_sec(기본 10초) 경과 AND 마지막 위치가 이탈 범위(외곽 %, 기본 20%) 안
- 시퀀스: 마지막 방향 20°(350ms)→2s / 위 10°(220ms)→2s / 아래 10°(260ms)→2s / 원위치(450ms)→4s /
  반대 X 20°+아래 10° 천천히(850ms, sad)
- 각 이동 중 + 0.65s 감지 정지, 대상 재발견 시 즉시 취소
- 옵션: 탐색 시 LCD 표정(doubt→sad→neutral) 사용 여부 (LCD off 모드면 값 유지·체크박스만 비활성)

수용 기준
- 대상이 화면 밖으로 나가면 시퀀스 실행, 중간에 다시 나타나면 즉시 트래킹 복귀
- **충돌 검증**: 추가 탐색 진행 중 수동 PTZ 또는 로컬 쓰다듬기 발생 시 즉시 중단
- `pytest`: 이탈 범위(%) 판정 및 탐색 시퀀스 취소 상태머신 단위 테스트 통과
```

---

## F09. 심심이 표현

```text
[F09] 심심이 표현을 구현해라.

- 조건: 홈 복귀 완료 + idle + 수동 홀드/탐색 아님
- 간격: 홈 복귀 타임 ~ 60초 랜덤
- 표현 A (토글): sleepy 5초 후 neutral (LCD off 모드면 생략)
- 표현 B (토글): 홈 기준 남은 이동 범위의 ±50% 내 랜덤 위치로 1200ms 이동 + LCD ON, 다음 이동은 홈 복귀 후
- 두 토글 모두 기본 ON, 아바타 설정 카드에 배치

수용 기준
- 홈 복귀 완료(`at_home_position == True`) + idle 상태에서만 발동하며, 모션/얼굴 감지 또는 수동 PTZ 시 즉시 중단
- LCD `off` 모드에서는 sleepy 표정 생략
- 두리번 이동 실행 시 LCD ON 및 홈 복귀 완료 전까지 다음 랜덤 이동 미발동
- `pytest`: 발동 조건·랜덤 간격(홈 복귀 타임~60초)·중단 조건 상태머신 단위 테스트 통과
```

---

## F10. 아바타 얼굴 런타임 변경

```text
[F10] 아바타 얼굴 변경을 구현해라.

- CoreS3 POST /api/cctv/face {face: default|cat|dog|bmp|oled}, SPIFFS /avatar_face.json에 저장, 부팅 시 복원
- 새 Face는 1회 생성 후 캐시, 생성 직후 initSprites() 호출, avatar.setFace()는 포인터 교체만
- 라이브러리 호환 수정:
  · `BMPFace.h`: `COLOR_DEPTH == 1` → `ctx->getColorDepth() == 1`
  · `OledFace.h`: 기본 생성자 대신 `Mouth(50, 90, 4, 60)`, `Eye(8, false)`, `Eye(8, true)` 사용
- 변경 시 LCD 잠깐 ON
- POST /api/cctv/expression {expression, duration_ms} (테스트용, 3초 후 neutral)

수용 기준
- 5종 연속 전환 시 매번 즉시 표시, 멈춤 없음
- **재부팅 영속성**: 얼굴 변경 후 CoreS3 재부팅 시 `/avatar_face.json`에서 마지막 얼굴이 복원되며 검은 화면 없음
```

---

## F11. 제어 웹 UI + 실시간 인식 모니터

### 참고 UI 스크린샷

````carousel
![브릿지 서버 제어 웹 UI - 상단(아바타 설정, LCD 모드, 자동 서보 트래킹 모드, 실시간 인식 모니터)](C:/Users/User/.gemini/antigravity/brain/6ab0df51-910e-49db-8b50-827ccdba196b/.user_uploaded/media_1797850322145_cc40b364.jpg)
<!-- slide -->
![브릿지 서버 제어 웹 UI - 하단(자동 서보 트래킹 모드, 추가 탐색, Reset/재시작 버튼)](C:/Users/User/.gemini/antigravity/brain/6ab0df51-910e-49db-8b50-827ccdba196b/.user_uploaded/media_1797850339492_c03a0757.png)
````

### 구현 프롬프트

```text
[F11] nas-bridge GET / 에 제어 웹 UI를 만들어라. (다크 테마, 2컬럼 레이아웃)

1. 왼쪽 컬럼 (위→아래 카드 순서)
   - 카드 1: "아바타 설정"
     · 얼굴 선택 버튼 5개 (가로 1행, 선택 시 파란 강조):
       `기본`(default) | `고양이`(cat) | `강아지`(dog) | `BMP`(bmp) | `OLED`(oled)
     · 부제목: `표정 테스트 (3초 후 Neutral 복귀)` + 2x3 그리드 버튼 6개:
       `Neutral`, `Happy`, `Angry`, `Sad`, `Doubt`, `Sleepy`
     · 체크박스 2개:
       - `심심이 표현 사용 (랜덤 sleepy)`
       - `심심이 두리번 사용 (홈 복귀 후 랜덤 이동)`
     · 하단 상태 텍스트: `현재 얼굴: <face>`
   - 카드 2: "LCD 모드"
     · 모드 버튼 4개 (가로 1행, 선택 시 파란 강조):
       `off (끄기)` | `motion (모션+얼굴)` | `face (얼굴만)` | `always (항상)`
     · 숫자 입력: `LCD OFF 타임아웃 (초)` (기본값 10)
     · 하단 상태 텍스트: `현재 모드: <mode> (로컬 쓰다듬기는 항상 동작)`
   - 카드 3: "자동 서보 트래킹 모드"
     · 모드 버튼 4개 (가로 1행, 선택 시 파란 강조):
       `off (끄기)` | `motion (모션)` | `face (얼굴)` | `hybrid (모션→얼굴)`
     · 체크박스: `좌우(Pan) 추적 방향 반전`
     · 숫자 입력: `미감지 시 홈 자동 복귀 타임 (초)` (기본값 30)
   - 카드 4: "추가 탐색"
     · 체크박스: `대상 소실 시 추가 탐색 (갸우뚱 탐색)`
     · 체크박스: `추가 탐색 시 LCD 표정 사용 (doubt → sad → neutral)`
       (LCD 모드가 off일 때는 기존 체크 값은 유지하고 체크박스만 비활성화)
     · 숫자 입력: `추가 탐색 작동 미감지 시간 (초)` (기본값 10)
     · 숫자 입력: `이탈 조건 범위 (외곽 %)` (기본값 20, 변경 시 실시간 인식 모니터 외곽 영역에 즉시 반영)
   - 카드 밖 하단 우측 정렬 액션 버튼 2개:
     · `Reset (기본값 복원)` (다크 레드 버튼)
     · `재시작 (CoreS3)` (파란 버튼, Reset 오른쪽 배치)

2. 오른쪽 컬럼: "실시간 인식 모니터" 카드
   - 헤더: 제목 `실시간 인식 모니터` + 우측 토글 버튼 `LIVE ON` / `LIVE OFF` (ON일 때 녹색 강조)
   - 프리뷰 프레임 (`GET /api/debug/frame.jpg`):
     · 상단 HUD: `<STATE> | MOT:<xx.x>%`
     · 오버레이: 얼굴 락온(초록 박스), 모션 영역(노랑 박스), 이탈 범위(외곽 N%, 보라/마젠타 사각형),
       중앙 데드존(±15%, 회색 사각형 + 중심 십자)
     · 이전 이미지 onload/onerror 완료 후 다음 요청 (폴링 누적 방지)
   - 범례 (1줄):
     `● 얼굴 락온  ● 모션 영역  ● 이탈 범위 (외곽 <N>%)  ● 중앙 데드존 (±15%)`
   - 하단 상태 요약 박스 (3줄):
     · `모드: <mode> | 상태: <state> | 모션율: <xx.xx>%`
     · `홈(Center): (<x>, <y>) | 서보마스크: <ON|OFF> | 수동PTZ홀드: <N>s`
     · `추적: <N> | 탐색: <N> | 홈복귀: <N>`

3. 공통 동작
   - 1.5초마다 /health 폴링으로 UI 상태 동기화 (포커스 중인 숫자 입력은 덮어쓰지 않음)
   - 선택 적용하지 않은 기능(예: F08/F09/F10 미포함 시)의 섹션/옵션은 조건부로 생략 가능
   - ※ 이 UI에는 Wi-Fi 스캔/SSID 전환 기능을 넣지 않는다.

수용 기준
- 모든 버튼·체크박스·숫자 입력 변경 후 페이지 새로고침 및 `nas-bridge` 컨테이너 재시작 시 값 유지
- 숫자 입력창 포커스 상태에서 1.5초 폴링이 입력 중인 값을 덮어쓰지 않음
- LCD 모드 `off` 선택 시 "추가 탐색 시 LCD 표정 사용" 체크박스만 비활성화되고 기존 체크 값은 유지됨
- "이탈 조건 범위 (외곽 %)" 변경 시 실시간 인식 모니터의 보라색 외곽 영역과 범례 수치가 즉시 반영됨
- `LIVE OFF` 전환 시 `/api/debug/frame.jpg` 요청이 완전히 중단됨
- `Reset (기본값 복원)` 클릭 시 모든 설정이 기본값으로 복원, `재시작 (CoreS3)` 클릭 시 CoreS3 재부팅 후 자동 재연결
```

---

## F12. 부팅 화면 Wi-Fi 정보

```text
[F12] Wi-Fi 연결 직후 CoreS3 화면에 `WiFi: <SSID> (<RSSI>dBm)`와 IP를 2.5초 표시하고 시리얼에도 출력해라.
연결 로직 자체는 변경하지 않는다.

수용 기준: 부팅 직후 2.5초간 SSID/RSSI/IP가 화면에 표시된 뒤 아바타 화면으로 정상 전환, 시리얼 출력과 값 일치
```

---

## F13. 진단 메트릭 (강력 권장)

**목적**: "왜 끊겼는지"를 원격으로 바로 알 수 있게 한다. 오늘 가장 아쉬웠던 부분입니다.

```text
[F13] /api/cctv/metrics의 system에 진단 필드를 추가해라. 기능 동작은 바꾸지 않는다.

- wifi_last_disc_reason, wifi_disc_reasons(최근 8개), wifi_total_disc_events
  (WiFi.onEvent(event, info)에서 info.wifi_sta_disconnected.reason 기록)
- wifi_channel, wifi_bssid
- reset_reason (esp_reset_reason())
- batt_pct, batt_mv, vbus_mv, charging (I2C 뮤텍스 안에서 읽기)
- uptime_ms는 이미 있음

수용 기준: 공유기 전원을 잠깐 끄면 reason 코드가 기록되고, 재부팅 시 reset_reason이 바뀐다
```

> [!TIP]
> 끊김 사유 코드 해석: `200` 비콘 타임아웃(신호/간섭), `201` AP 못 찾음, `202` 인증 실패, `15` 4-way 핸드셰이크 타임아웃, `8` 자진 해제.
> `reset_reason`: `1` 전원 ON, `3` 소프트웨어 리셋, `4` 패닉, `6/7` 워치독, `9` **브라운아웃(전압 부족)**.

---

## F14. 30분 스트레스 테스트 로거

```text
[F14] nas/scripts/stress_logger.py를 만들어라. (Python 3.8 호환, from __future__ import annotations)

- 1초마다 CoreS3 metrics + go2rtc /api/streams 폴링 → CSV + 요약 JSON
- 합격 기준: drop ≤ 5%, wifi_reconnects 0, psram_alloc_fails 0, mjpeg_disconnects 0
- 불합격 시 다음 폴백 제안 (FPS↓ → JPEG Q↓ → 해상도↓)
- nohup 백그라운드 실행 가능

수용 기준: 1분 단축 실행 시 CSV·요약 JSON 생성 확인, 임계 초과 모의 데이터(drop > 5%) 입력 시 폴백 제안 출력 확인
```

---

## 넣지 않기로 한 기능과 이유

| 기능 | 결과 | 이유 |
|---|---|---|
| 2차 SSID + 런타임 자동 failover | ❌ 폐기 | 스트리밍 중 재연결로 끊김 증가, 원인 추적 어려움 |
| 부팅 시 1·2차 감도 비교 선택 | ❌ 폐기 | 위치에 따라 원치 않는 SSID에 붙어 포트포워딩/신호 문제 발생 |
| 수동 감도 스캔 / 1·2차 전환 버튼 | ❌ 폐기 | 스트리밍 중 스캔 시 드라이버 정지 위험 |
| UI Wi-Fi 연결 정보 / 전환 이력 | ❌ 폐기 | 실익 대비 복잡도 증가 |
| 런타임 해상도 변경 | ❌ 금지 | GC0308 cam_task / I2C 데드락 |

---

## 네트워크 환경 체크리스트 (코드 외)

- 2.4GHz **채널 크기 20MHz**, 메인 공유기와 서브 AP 채널 분리 (1 / 6 / 11)
- IoT 기기가 많은 공유기에는 CCTV를 붙이지 않는 것이 유리 (현재 `home`은 2.4GHz 기기 35대+)
- CoreS3는 DHCP 고정 할당, 포트포워딩 1:1 3개
- 배터리 단독 구동 시 스트리밍 전류 피크로 브라운아웃 가능 → 5V 2A 이상 USB 전원 권장, F13으로 `reset_reason=9` 확인

---

## 공통 회귀 & 실환경 검증 체크리스트

기능을 추가할 때마다 아래 항목 중 해당 영역을 반드시 재확인합니다.

| 영역 | 검증 방법 | 합격 기준 |
|---|---|---|
| **펌웨어 빌드 회귀** | `pio run -e m5stack-cores3-cctv` + `pio run -e m5stack-cores3` | 두 env 모두 에러 없이 빌드 |
| **NAS Bridge 단위 테스트** | `pytest nas/bridge/tests` | ONVIF SOAP, 설정 영속화/Reset, 트래킹·탐색·심심이 상태머신 100% 통과 |
| **실사용 위치 안정성** | 설치 예정 방에서 10~30분(F14) 측정 | `drop ≤ 5%`, `wifi_total_disc_events = 0`, `reset_reason` 변동 없음 |
| **전원 안정성** | USB 5V 2A vs 배터리 단독 비교 | 브라운아웃(`reset_reason=9`) 0회, `batt_mv` 급락 없음 |
| **네트워크 단절 복구** | Wi-Fi 30초 차단 또는 CoreS3 재부팅 | 수동 개입 없이 CoreS3 → go2rtc → Bridge → UI 자동 복구 |
| **스트림 재접속 누수** | `:81`, `:82` 10회 반복 연결·해제 | PSRAM/Heap 누수 및 소켓 고갈 없음 |
| **상태 충돌 매트릭스** | 쓰다듬기 × PTZ / 수동 PTZ 홀드 × 자동트래킹·탐색·심심이 | 우선순위 높은 로컬/수동 조작이 항상 자동 동작을 차단·취소 |

---

## 권장 진행 순서

1. **F00 → F13 → F12** (펌웨어 기반 + 진단을 먼저 확보)
2. **F01 → F14** (NAS 연동 후 30분 테스트로 기준선 확보)
3. **F02 → F06** (Surveillance Station + 수동 PTZ)
4. **F05 → F04 → F03** (감지 + 표시)
5. **F07 → F08 → F09** (자동 트래킹 계열)
6. **F10, F11** (편의 기능)

각 단계 후 F14를 다시 돌려 **성능 회귀가 없는지** 확인하세요.
