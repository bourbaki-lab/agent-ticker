# Agent Ticker

> macOS 모니터 가장자리에 증권거래소 전광판처럼 떠서 로컬 AI 코딩 에이전트(**Antigravity**, **Claude Code**, **Codex**), **Mac 시스템 리소스(CPU·RAM·배터리)**, 그리고 **커스텀 Push/Webhook 알림**을 전문 노출 없이 한 줄 뉴스 헤드라인으로 흘려주는 네이티브 플로팅 앱입니다.

[English Documentation (README.md)](README.md) · [v1.1.0 설치 파일(DMG) 다운로드](https://github.com/bourbaki-lab/agent-ticker/releases/tag/v1.1.0)

![Agent Ticker macOS 실사용 데모](docs/demo.webp)

<sub>실제 macOS 데스크톱 35초 실사용 화면 — 호버 정지 · 블라인드 모드 · 설정 창 및 4종 테마 전환 · Apple 온디바이스 번역 · 터미널 Push API · 1080p 60fps 원본: [`docs/demo.mp4`](docs/demo.mp4)</sub>

---

## 주요 특징

- **네이티브 macOS 플로팅 전광판 (`NSPanel` + `WKWebView`)**: 모든 데스크톱(Space) 및 전체 화면 위에서 키보드 포커스를 뺏지 않고 부드럽게 동작하며, 외부 런타임 의존성이 없습니다.
- **실시간 추론 중계 모드 (`💭` 기본 ON) + Apple 온디바이스 번역**: 단순 `작업중/완료` 표시를 넘어, 진행 중인 세션의 실제 추론 흐름(최대 ~110자, Antigravity `thinking`·포커스, Codex `reasoning.summary`·중간 브리핑, Claude Code `thinking`·중간 사고 발언·도구 의도)을 프라이버시 방화벽 통과 후 한 줄 뉴스 속보로 중계합니다. 설정에서 컴팩트 모드로 전환하거나 **Apple 온디바이스 번역(macOS 15+, 100% 오프라인, API 키·외부 전송 없음)**을 켜 영문 추론을 한국어로 자동 번역할 수 있습니다.
- **남은 한도(Quota) 주기 표시 (`⚡ QUOTA`)**: Antigravity(`agy usage --json`, 5분 캐시)·Codex(로컬 JSONL `rate_limits`)·Claude Code(패시브 훅 또는 15분 캐시 OAuth)의 잔여 한도 `%`를 한 줄로 흐르게 하며 40%/15% 미만 시 주황/빨강으로 자동 경고합니다(설정에서 켜고 끄기 가능).
- **데스크톱 앱 + 터미널 CLI 통합 감지 및 클릭 점프**: Antigravity(`AGY` / `AGY CLI`), Claude Code(`CLAUDE` / `CLAUDE CLI`), Codex(`CODEX` / `CODEX CLI`)의 데스크톱 앱과 터미널 CLI 세션을 모두 자동 구분·수집합니다. 클릭 시 데스크톱 세션은 Codex(`codex://threads/<UUID>`), Claude(`claude://resume?session=<UUID>`), Antigravity 창으로 이동하며, CLI 세션은 실행 중인 터미널(`Ghostty` · `cmux` · `iTerm` · `Warp` · `WezTerm` · `Alacritty` · `Kitty` · `Terminal`)을 우선 포커스합니다.
- **상시 프라이버시 방화벽**: 텍스트가 화면에 도달하기 전에 API 키(`sk-`, `sk_live_`, `ghp_`, `AIza`, `AKIA`, `xox*`), JWT, PEM 개인키, Bearer 토큰, 이메일, IP, URL, 주민등록번호, 전화번호, HTML 태그, 공백 포함 파일 경로를 자동 차단하고 28자 이내 헤드라인으로 압축합니다.
- **즉시 블라인드 모드 (`⌃⌥⌘B`)**: 단축키 한 번(또는 좌측 `LIVE` 배지 클릭)으로 모든 프로젝트명·세션 제목을 중립 표기(`세션 #1 작업 진행 중`, `코덱스 워커 3건 실행 중`)로 전환해 화면 공유·녹화·사무실 환경에서도 안심하고 쓸 수 있습니다.
- **시각적 멀티모니터 설정 창**: 연결된 모든 모니터의 실제 물리 배치를 미니맵으로 그려주며, 클릭 한 번으로 전광판을 원하는 모니터로 옮기거나 **여러 대 동시 표시**할 수 있습니다.
- **4종 전광판 테마 실시간 전환**:
  - **D+ 고가독성 슬림 앰버** *(기본)* — 선명한 밝은 앰버 LED 서체 + 옅은 스캔라인
  - **A. 증권거래소 LED 도트 매트릭스** — 도트 격자 + 네온 발광 + 빛 스윕
  - **B. 블룸버그 뉴스 속보 바** — 좌측 고정 오렌지 `LIVE` 배지 + 고대비 서체
  - **C. macOS 글래스 네온 독** — 반투명 유리 플로팅 바 + 반짝임 구분자
- **한국어 / 영어 자동 감지 및 실시간 전환**: macOS 시스템 언어에 맞춰 자동 전환되며, 설정 창과 메뉴바에서 `자동 / English / 한국어`를 즉시 바꿀 수 있습니다.
- **무끊김 연속 스크롤**: `requestAnimationFrame` 기반 픽셀 스크롤 + 마우스 오버 시 부드러운 감속 정지(`⏸ PAUSED`) + 3초 주기 인플레이스 갱신(처음으로 튀는 현상 없음) + 항목 클릭 시 해당 앱으로 즉시 이동.
- **로컬 Push / Webhook API 내장**: CLI(`agent-ticker push`) 또는 로컬 전용 HTTP(`POST http://127.0.0.1:18745/api/push`)로 빌드·렌더·자동화 알림을 전광판에 바로 흘릴 수 있습니다.

---

## 빠른 시작

### 요구 사항
- macOS 13.0 이상 (Apple Silicon / Intel)
- Xcode Command Line Tools (`xcrun swiftc`)
- Python 3

### 빌드 및 실행
```bash
git clone https://github.com/bourbaki-lab/agent-ticker.git
cd agent-ticker
bash build.sh
open dist/AgentTicker.app
```

> **`.dmg` / `.zip` 설치 참고**: 배포 파일은 로컬 ad-hoc 서명 상태입니다. macOS Gatekeeper 경고가 뜨면 `AgentTicker.app` 우클릭 → **열기** (또는 `xattr -cr /Applications/AgentTicker.app`)로 1회 허용하거나, 위처럼 `bash build.sh`로 직접 빌드해 실행할 수 있습니다.
> **macOS 키체인 팝업 안내 (Claude 잔여 한도)**: ad-hoc 서명 앱에서 **잔여 한도** 소스를 켜면 첫 실행 또는 재빌드 시 `/usr/bin/security`로 Claude Code OAuth 토큰을 확인할 때 키체인 접근 팝업이 1회 뜰 수 있습니다. 한도 표시를 원하면 허용하거나, 설정에서 **잔여 한도** 소스를 끄거나 `~/.agent-ticker/claude-quota.json` 패시브 파일을 사용할 수 있습니다.
> 커스텀 에이전트 경로 환경변수(`CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `ANTIGRAVITY_APP_DATA_DIR`, `ANTIGRAVITY_CLI_DATA_DIR`)도 자동으로 인식합니다.

빌드 시 `~/.local/bin/agent-ticker` CLI 도구가 함께 설치됩니다:
```bash
agent-ticker open        # 전광판 실행
agent-ticker settings    # 멀티모니터 설정 창 열기
agent-ticker status      # 현재 수집된 마스킹 JSON 확인
agent-ticker restart     # 재시작
agent-ticker stop        # 종료
agent-ticker push --tag BUILD --tone green "릴리즈 빌드 테스트 통과"
```

---

## 단축키 및 조작법

| 단축키 / 조작 | 동작 |
|---|---|
| `⌃⌥⌘B` 또는 좌측 `LIVE` 배지 클릭 | **블라인드 모드** 즉시 전환 |
| `⌃⌥⌘H` | 전광판 표시 / 숨기기 |
| `⌃⌥⌘T` | **클릭 통과 모드** (마우스 클릭이 아래 창으로 통과) |
| 전광판에 마우스 올리기 | 부드럽게 감속 일시정지 (`⏸ PAUSED`) |
| 흐르는 항목 클릭 | 해당 앱(`Antigravity`, `Claude`, `ChatGPT`, `Activity Monitor` 등)으로 즉시 이동 |
| 우측 `⚙` 아이콘 클릭 / 바 위 우클릭 | 설정 창 또는 빠른 메뉴 열기 |

---

## 외부 스크립트 Push / Webhook 연동

앱 실행 중 `127.0.0.1:18745` 로컬 전용 서버가 자동 활성화됩니다(외부 Origin·DNS 리바인딩 `403` 차단, 16KB 초과 `413` 차단, 앱 종료 시 자동 종료).

```bash
curl -sS -X POST http://127.0.0.1:18745/api/push \
  -H "Content-Type: application/json" \
  -d '{
    "id": "render-01",
    "tag": "DONE",
    "title": "영상 최종 렌더링 완료",
    "meta": "방금",
    "tone": "green",
    "blindTitle": "배치 작업 완료",
    "ttlSeconds": 1800
  }'
```

`tone` 값: `amber`, `green`, `cyan`, `red`, `gold` (`"state": "APPROVAL"` 지정 시 반짝이는 승인 대기 하이라이트 적용 · 설정의 `✦ 승인 대기 훅` 또는 `agent-ticker hooks install`로 Claude/Codex 실시간 권한 승인 감지도 가능)

---

## 테스트 및 릴리즈 패키징

```bash
# 전체 단위·회귀 테스트 실행
python3 -m unittest discover -s Tests -p "test_*.py"

# macOS DMG + ZIP + SHA256SUMS.txt 생성
bash scripts/release.sh 1.1.0
```

## 라이선스

[MIT](LICENSE)
