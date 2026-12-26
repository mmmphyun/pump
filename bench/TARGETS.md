# `pump` 정량 벤치마크 목표 (`bench/TARGETS.md`)

`pump`가 Blood `v0.0.23`의 제로 할당·컴파일 타임 의존성 주입 특성을 실제로 유지하는지, 그리고 타 언어 백엔드 프레임워크 대비 무엇이 얼마나 달라지는지 동일한 조건에서 수치로 측정한다.

## 1. 지표 분리 원칙

- **결정적 지표(하드웨어 무관):** 힙 할당 수(`@budget(max_heap_allocs: 0)`), 배포 아티팩트 크기(단일 네이티브 바이너리 vs 런타임+의존성), 형식 검증 상태 공간 소진률(`pkg/verify`).
- **런타임 타이밍 지표(호스트·VM 변동 포함):** 처리량(RPS), 지연(`p50`/`p95`/`p99`), 콜드 스타트(기동부터 `/readyz` `200` 응답까지 10회 중앙값), 안정 상태 RSS(MiB). 모든 수치는 실행 환경(OS, CPU, Blood/Python/Node 버전, GitHub Actions CI Run ID)과 함께 기록한다.

## 2. 결정적 목표

| 지표 | 목표 | 검증 수단 |
|---|---|---|
| 미들웨어·검증·전이 핫 패스 힙 할당 | `0 allocs` | `@budget(max_heap_allocs: 0)` 테스트 래퍼 |
| 배포 바이너리 크기 (`--release`) | `< 15 MiB` (단일 실행 파일) | 빌드 출력 파일 바이트 실측 |
| `AuthGuard` 우선순위 (`401 -> 404/405 -> 403`) | 전수 소진(`30` 조합, `31` 상태) | `pkg/verify` `verify.Model` |
| `Idempotency` 상태 전이 결정 | 전수 소진(`22` 조합, `23` 상태) | `pkg/verify` `verify.Model` |
| `DrainState` 상태 전이 단조성 | 전수 소진(`16` 전이 엣지, `5` 상태) | `pkg/verify` `verify.Model`(`5` 상태) + `4x4` 전수 루프(`16` 엣지) |
| `ConcurrencyLimit` 상한·비음수 불변식 | 전수 소진(`5` 상태) | `pkg/verify` `verify.Model`(`max_inflight = 3`, `5` 상태) |

## 3. E2E 시나리오 및 공정성 규칙

모든 서버는 **단일 워커(1 프로세스, 1 리액터/이벤트 루프)**로 기동하고 동일한 4개 엔드포인트와 신뢰 경계 미들웨어(`RequestId`, `SecurityHeaders`, `Cors`, `AuthGuard(Bearer)`, `RateLimit`, `Validator`, JSON 직렬화/역직렬화)를 수행한다.

- **S1 (`401` 미인증 거부):** `GET /v1/tasks/1` (토큰 없음) -> `401` `application/problem+json`
- **S2 (`422` 입력 검증 거부):** `POST /v1/tasks` (유효 Bearer + 잘못된 JSON 필드) -> `422` `application/problem+json`
- **S3 (`200` 인증 JSON 조회):** `GET /v1/tasks/1` (유효 Bearer) -> `200` JSON
- **S4 (`201` 인증 JSON 생성):** `POST /v1/tasks` (유효 Bearer + 유효 JSON) -> `201` JSON

추가 공정성 규칙:
- 모든 벤치마크는 HTTP/1.1 Keep-Alive 연결 풀을 사용하고, 측정 전 워밍업 요청을 먼저 보낸다.
- `RateLimit` 버스트는 측정 요청이 `429`로 오염되지 않도록 충분히 크게 설정하되, 리미터 경로 자체는 매 요청 실제 실행한다.
- Blood `pump`와 순수 `pkg/http`(`raw_http_server`)를 함께 측정해 `pump` 미들웨어 계층의 순수 오버헤드를 분리한다.

## 4. 런타임 목표 임계치 (단일 워커 기준)

| 비교 대상 | RPS 목표 | `p99` 지연 목표 | 콜드 스타트 목표 | 안정 RSS 목표 |
|---|---|---|---|---|
| `pump` vs bare `pkg/http` (`raw_http_server`) | `>= 85%` (오버헤드 `<= 15%`) | `<= 1.2x` | 동등 (`<= 1.5x`) | 동등 (`<= 1.3x`) |
| `pump` vs FastAPI + Uvicorn + Pydantic v2 (Python) | `>= 5x` | `<= 0.25x` | `>= 10x` 빠름 (`<= 25 ms`) | `>= 3x` 낮음 (`<= 15 MiB`) |
| `pump` vs Express / Node.js | `>= 2x` | `<= 0.5x` | `>= 5x` 빠름 | `>= 4x` 낮음 |

> 참고: 단일 워커 시스템 언어 비교군(예: Rust Axum)이 설치·빌드 가능하면 체리피킹 없이 실측치와 트레이드오프를 함께 공개한다.

## 5. 미달 시 조치

- `pump` vs `raw_http_server` 오버헤드가 `15%`를 넘으면 `blood bench` 마이크로 벤치마크와 프로파일로 할당·복사 원인을 특정하고, `25%` 초과 시 구조 개선을 선행한다.
