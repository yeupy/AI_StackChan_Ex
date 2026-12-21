---
description: Always apply the [공통 전제] (common premise & technical constraints) before executing any feature implementation prompt
---

# 기능 구현 프롬프트 공통 전제 자동 적용 규칙

사용자가 기능 구현 프롬프트(예: `[F00]`~`[F14]` 또는 개별 기능 요청)를 실행할 때, 프롬프트에 `[공통 전제]`가 명시적으로 붙어 있지 않더라도 **항상 아래 `[공통 전제]`를 먼저 적용한 상태에서 구현을 진행**한다.

## [공통 전제]
- **프로젝트**: `d:\repo\AI_StackChan_Ex` (M5Stack CoreS3 + Takao Base, `M5_SCS` 서보)
- **펌웨어**: PlatformIO, 신규 env `m5stack-cores3-cctv` (`env:m5stack-cores3` 확장, `-DCCTV_IDLE_MODE`). 기존 다른 env는 동작이 바뀌면 안 된다.
- **NAS**: Synology DS718+ (Intel J3455, VA-API). 프로젝트 경로 `/volume1/docker/stackchan-cctv/`
- **NAS 접속**: 로컬 SSH 별칭 `nas`만 사용한다. 자격 증명·IP·비밀번호를 코드/문서/응답에 쓰지 않는다.
- **설정 분리**: CoreS3 주소·포트는 하드코딩하지 말고 환경변수/`.env`로 받는다 (`CORES3_IP`, `CORES3_HTTP_PORT` 등).
- **Git 정책**:
  - 기능(`Fxx`) 구현 시작 시 `feat/Fxx-<짧은이름>` 브랜치를 생성해 작업한다 (예: `feat/F00-cores3-cctv`, `feat/F01-nas-stack`). 의존 기능이 있으면 선행 브랜치가 머지된 기준 브랜치에서 분기하거나, 미머지 상태일 경우 선행 브랜치에서 분기하고 이를 완료 보고에 명시한다.
  - 각 기능(`Fxx`)의 구현과 빌드·단위 테스트 검증이 모두 통과하면, 해당 기능 변경 파일만 명시적으로 스테이징(`git add <파일>`)해 적절한 커밋 메시지(예: `feat(F00): ...`, `fix(F00): ...`)와 변경 요약을 적어 자동으로 `git commit`한다.
  - `.env`, 자격 증명, `__pycache__`, 빌드 산출물, 범위 밖 변경 파일은 커밋에서 제외한다.
  - `/swarm` 등 병렬 작업 시에는 워커가 직접 `git checkout`/`git commit`하지 않고, 검증 완료 후 coordinator가 기능별 브랜치를 순차 생성·커밋해 파일/index lock 충돌을 방지한다. (독립 worktree 사용 시 untracked `.agents/` 미복사 주의)
  - `git push`, 태그, 기준 브랜치로의 머지는 사용자가 명시적으로 요청할 때만 한다.
- **단일 범위**: 한 번에 요청된 기능 하나만 구현하고, 범위 밖 파일은 건드리지 않는다.
- **빌드·테스트 검증**:
  - 기능 구현 시 반드시 `.agents/docs/unit_test_design.md`에서 해당 기능(`Fxx`)의 단위 테스트 케이스 및 상태 충돌 시나리오를 확인하고, **단위 테스트 코드 작성 및 실행까지 함께 포함**해 완료한다.
  - 펌웨어 변경 시 `pio test -e native`(순수 로직 단위 테스트)와 `m5stack-cores3-cctv` / `m5stack-cores3` 두 env 빌드를 모두 실행해 회귀가 없음을 확인한다.
  - `nas-bridge` / `nas/scripts` 변경 시 `nas/bridge/tests/`에 `pytest` 단위 테스트를 추가/실행해 통과시킨다.
- **완료 보고**: 변경 파일 목록, 빌드/테스트 결과, 실장비 검증 결과(수치)를 보고한다.

## [반드시 지킬 기술 규칙]
1. **Wi-Fi 절전 해제**: 연결 직후와 스트리머 시작 시 `WiFi.setSleep(false)`를 반드시 호출한다 (모뎀 절전 시 송신 지연 수 초, 패킷 손실 60%+).
2. **스트리밍 중 스캔 금지**: 스트리밍 중 `WiFi.scanNetworks()` 등 Wi-Fi 스캔을 금지한다 (드라이버 정지/끊김 유발).
3. **Avatar 일시정지**: `vTaskSuspend()` 사용 금지 → `drawLoop` 협력적 pause 플래그 사용 (SPI 데드락 방지).
4. **런타임 Face 초기화**: 런타임에 생성한 `Face` 객체는 반드시 `initSprites()`를 호출해야 화면이 그려진다.
5. **I2C 직렬화**: I2C(`M5.In_I2C`, 카메라 SCCB, IMU, 전원 IC) 접근은 재귀 뮤텍스로 직렬화한다.
6. **incbin 캐시 갱신**: `incbin`(`config.html`/`config.js`) 수정 시 `.pio/build/<env>/src/WebAPI.cpp.o`를 삭제하고 빌드한다.
7. **해상도 고정**: GC0308은 RGB565 캡처 후 소프트웨어 JPEG 인코딩이며, QVGA(320x240)/10FPS가 현실적 상한이다. 런타임 해상도 변경 금지.
8. **플래싱 복구**: 포트 사라짐/`PermissionError` 시 Reset 길게 눌러 다운로드 모드 진입 후 `--before no_reset`으로 재시도한다.
