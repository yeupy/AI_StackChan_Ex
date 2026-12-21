---
description: NAS SSH access rule — use local SSH config alias without credentials or IP addresses
---

# NAS SSH 접속 규칙

- NAS 접속 시 SSH 자격 증명(계정명, 비밀번호 등)이나 IP 주소/호스트명을 프롬프트, 명령어, 코드, 응답에 직접 넣지 않는다.
- 반드시 로컬 SSH 설정(`~/.ssh/config`)에 정의된 호스트 별칭 `nas`을 사용한다 (예: `ssh nas ...`, `scp -O ... nas:...`).