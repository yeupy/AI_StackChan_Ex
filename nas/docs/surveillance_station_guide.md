# Synology DS718+ Surveillance Station & 1차 프로토타입 검증 가이드

본 가이드는 **M5Stack CoreS3 (`m5stack-cores3-cctv`) + Synology DS718+ NAS** 1차 프로토타입(`IDLE_CCTV` 단일 모드)의 Docker 배포, Surveillance Station 모션 녹화 및 10초 ONVIF PTZ 홀드 설정, 그리고 부하·인터랙션 검증 체크리스트를 정리합니다.

---

## 1. DS718+ Docker 배포 (`go2rtc` + `nas-bridge`)

### 1.1 사전 준비
1. DS718+ DSM의 **Container Manager**(또는 Docker) 패키지가 설치되어 있어야 합니다.
2. 본 저장소의 `nas/` 폴더를 DS718+의 공유 폴더(예: `/volume1/docker/stackchan-cctv/`)로 복사합니다.
3. `.env.example`을 `.env`로 복사하고 LAN 환경에 맞게 수정합니다:
   ```bash
   cp .env.example .env
   vi .env
   # CORES3_IP=192.168.0.115
   # NAS_IP=192.168.0.10
   ```
4. DS718+ Intel Quick Sync (`/dev/dri/renderD128`) 확인:
   ```bash
   ls -l /dev/dri
   ```
   - `/dev/dri`가 없다면 `docker-compose.yml`의 `devices: [/dev/dri:/dev/dri]`를 주석 처리하고, `go2rtc/go2rtc.yaml`의 `stackchan` 스트림을 `stackchan_sw` (`libx264 -preset ultrafast`)로 변경합니다.

### 1.2 배포 절차 (`scp -O` + 재시작)
저장소의 `nas/` 구성 파일을 SSH 별칭 `nas`의 `/volume1/docker/stackchan-cctv/`로 복사합니다. (`-O` 옵션은 Synology DSM 레거시 SCP 호환용입니다.)

```bash
# 1) 구성 파일 복사 (nas SSH 별칭 사용, 자격 증명/IP 하드코딩 금지)
scp -O -r nas/docker-compose.yml nas/go2rtc nas/bridge nas/scripts nas:/volume1/docker/stackchan-cctv/
# app.py만 수정한 경우 단일 파일 복사
scp -O nas/bridge/app.py nas:/volume1/docker/stackchan-cctv/bridge/app.py
```

### 1.3 컨테이너 기동 및 재시작
최초 기동 또는 `Dockerfile`/`requirements.txt` 변경 시에는 빌드를 포함해 기동합니다.

```bash
ssh -t nas "cd /volume1/docker/stackchan-cctv && sudo docker compose up -d --build"
```

`./bridge/app.py`는 `:ro` 볼륨 마운트되어 있으므로 `app.py`만 수정한 경우 재빌드 없이 재시작만으로 반영됩니다.
- **DSM UI**: **Container Manager → 프로젝트/컨테이너**에서 `stackchan-nas-bridge`(또는 `stackchan-go2rtc`) 재시작
- **SSH CLI**:
  ```bash
  ssh -t nas "sudo docker restart stackchan-nas-bridge"
  # go2rtc.yaml 변경 시
  ssh -t nas "sudo docker restart stackchan-go2rtc"
  ```

- `go2rtc` 상태 확인: `http://<NAS_IP>:1984` (WebUI에서 `stackchan` 스트림 재생 확인)
- `nas-bridge` 상태 확인: `http://<NAS_IP>:8088/health`
- CoreS3 텔레메트리 확인: `http://<CORES3_IP>/api/cctv/metrics`

---

## 2. Synology Surveillance Station 설정

### 2.1 ONVIF 카메라 등록 (RTSP + PTZ 연동)
1. **Surveillance Station → IP 카메라 → 추가 → 수동 추가**
2. 연결 정보 입력:
   - **이름**: `StackChan-CoreS3`
   - **브랜드**: `[ONVIF]`
   - **모델**: `일반_ONVIF`
   - **IP 주소**: `<NAS_IP>` (DS718+ 본인 IP)
   - **포트**: `8088` (`nas-bridge` ONVIF SOAP 포트)
   - **사용자 이름 / 패스워드**: 임의 입력(1차 프로토타입 내부망 무인증 브릿지)
3. **연결 테스트** 클릭 → 320x240 (QVGA) 영상 미리보기 및 PTZ 지원 확인 후 저장.
   - *(대안)* ONVIF 탐색이 지연될 경우 브랜드 `[사용자 정의]` → `스트리밍 - RTSP`, 경로 `<NAS_IP>:8554/stackchan`으로 등록할 수 있습니다.

### 2.2 모션 감지 전용 녹화 설정 (연속 녹화 비활성화)
1. 등록된 카메라 선택 → **편집 → 녹화 설정**:
   - **사전 녹화 시간(Pre-recording)**: **`5초`** (권장 범위: `3~5초`)
   - **사후 녹화 시간(Post-recording)**: **`15초`** (권장 범위: `10~15초`)
2. **녹화 설정 → 일정**:
   - **연속 녹화(회색)**를 전부 지우고, **모든 요일·시간대에 `동작 감지(초록)`만 채움**.
3. **이벤트 감지 → 동작**:
   - **감지 소스**: **`Surveillance Station 기준`** 선택 (CoreS3 온디바이스 연산 제외).
   - **초기 권장값**: `민감도 85`, `임계값 15` (무동작 구간 오탐 테스트 후 영역 마스킹 및 임계값 미세 조정).
   - `짧은 동작 무시` 옵션이 있다면 `1초`로 설정해 조명 플리커 오탐을 억제합니다.

### 2.3 수동 ONVIF PTZ 10초 홀드 확인
- Surveillance Station **라이브 뷰(모니터 센터)**에서 PTZ 화살표를 클릭하면:
  1. `nas-bridge`가 ONVIF `ContinuousMove`/`RelativeMove`를 수신하고 **`manual_ptz_hold_until = now + 10s`**를 갱신합니다.
  2. CoreS3 `POST /api/cctv/ptz` (`source: "manual_ptz"`)로 전달되며 CoreS3도 내부 10초 홀드 타이머를 동시에 갱신합니다.
  3. 홀드 중에는 자동 트래킹(`auto_track`) 명령이 NAS와 CoreS3 양쪽에서 모두 차단됩니다.

---

## 3. 필수 검증 테스트 체크리스트

### 3.1 테스트 ①: 최대 송출 스트레스 테스트 (LCD OFF 기준선)
LCD가 꺼진(`lcd_on: false`) 기본 상태에서 `nas/scripts/stress_logger.py`를 실행합니다.

```bash
# 1단계: 320x240 (QVGA 고정), Q=80, 10 FPS (15~30분 기준선 테스트)
python3 scripts/stress_logger.py --cores3-ip 192.168.0.115 --go2rtc-url http://127.0.0.1:1984 --quality 80 --fps 10 --duration-min 30

# 2단계: 320x240 (QVGA 고정), Q=75, 8 FPS (약전계 폴백 테스트)
python3 scripts/stress_logger.py --cores3-ip 192.168.0.115 --go2rtc-url http://127.0.0.1:1984 --quality 75 --fps 8 --duration-min 30
```

| 검증 항목 | 합격 기준 (30분 연속) | 측정 소스 |
|---|---|---|
| 프레임 드롭률 | **`≤ 5%`** | `stress_*_summary.json` (`drop_rate_pct`) |
| Wi-Fi 재연결 횟수 | **`0회`** | CoreS3 `/api/cctv/metrics` (`wifi_disconnects`, `wifi_reconnects`) |
| PSRAM 할당 실패 | **`0회`** | CoreS3 `/api/cctv/metrics` (`psram_alloc_fails`) |
| RTSP `Connection Lost` | **`0회`** | `go2rtc` + Surveillance Station 로그 센터 |

**미달 시 단계적 폴백 순서** *(GC0308 런타임 해상도 변경은 금지, QVGA 고정)*:
1. **FPS 하향**: `10 → 8`
2. **JPEG 품질 하향**: `80 → 75 → 65`
3. **네트워크/전원 점검**: `wifi_last_disc_reason`, `reset_reason`, `batt_mv` 확인

---

### 3.2 테스트 ②: Surveillance Station 모션 녹화 검증
- [ ] **무동작 30분 구간**: 카메라 앞 무동작 상태에서 녹화 이벤트 오탐 건수 기록(목표 0건; 오탐 시 감지 영역/임계값 조정).
- [ ] **사전/사후 버퍼 무결성**: 초시계/스마트폰 시계 앞에서 5초간 손 흔들기 → 저장된 클립이 동작 시작 **`3~5초` 전**부터, 동작 종료 **`10~15초` 후**까지 16kHz 오디오와 함께 끊김 없이 저장되었는지 확인.

---

### 3.3 테스트 ③: 웨이크 / 쓰다듬기 / PTZ 충돌 검증

| ID | 절차 | 확인 로그 및 기대 동작 | Pass |
|---|---|---|---|
| **W-1** | 부팅 직후 1분 대기 | `[CCTV][LCD] OFF (sleep)`, `/api/cctv/metrics`에서 `lcd_on: false` 유지, RTSP 스트림 정상 | [ ] |
| **W-2** | 카메라 앞 얼굴 진입 후 퇴장 (3회 반복) | 진입 시 `lcd_on: true` + 표정 렌더링; 퇴장 후 정확히 **10초** 뒤 `LCD=OFF`; 깜빡임(채터링) 0회 | [ ] |
| **W-3** | LCD OFF 상태에서 머리 쓰다듬기 (Si12T / IMU) | 즉시 `LCD=ON` + `expr=happy`, `servo_torque_held: true` (2초 후 `torque restored`) | [ ] |
| **W-4** | **W-3 직후 2초 이내** 수동 ONVIF PTZ 전송 | 서보 무동작(기어 보호) + `[CCTV][PTZ] DROPPED ... during 2s pet hold` + `ptz_hold_rem_ms ≈ 10000` 갱신 | [ ] |
| **W-5** | 쓰다듬기 후 **얼굴 없이 10초** 경과 | `[CCTV][MERGE] pet 10s expired + no face -> LCD=OFF` | [ ] |
| **W-6** | 쓰다듬기 후 **얼굴 유지한 채 10초** 경과 | `[CCTV][MERGE] pet 10s expired + face active -> expr=neutral LCD=ON (extended 10s)` | [ ] |
