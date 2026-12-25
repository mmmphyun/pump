# Changelog

All notable changes to `pump` will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) within Blood pre-1.0 constraints.

## [0.2.1] - 2026-12-25

### Fixed
- `ops/package.blood`: 외부 소비자 설치를 차단하던 `pump` `.Path` 의존성을 워크스페이스·잠금 이름 참조로 수정.
- `core/src/middleware.blood`: `raw_header_bounds` 및 `next_raw_header_line` 공용 스캐너로 통합하고 단독 LF, 내부 빈 줄, 비-`tchar` 헤더명(`http.token_end`)을 `400`으로 거부.
- `examples/modular_app`: `PORT` 환경 변수(기본 `8080`, ASCII 숫자·선행 `'0'` 금지·`1-65535`) 검증 추가.
- `bench/baselines`: FastAPI 공백 제목 거부 및 `\A`/`\Z` 요청 ID 정규식, Express `express.json()` 인증 후 배치 및 `/^\d+$/` ID 검증 정렬.

### Changed
- `bench/middleware_bench/`: `core/src/middleware_bench.blood`를 독립 워크스페이스 멤버로 분리해 외부 소비자 `blood check` 시 `std.perf.Bencher.step` 권한 거부 제거.
- `core/package.blood`, `ops/package.blood`: 패키지 버전 `0.2.1` 동기화.
- `core/src/validate_fuzz_tests.blood`: `@tag("vm-fuzz")` 부여 및 CI 릴리즈 테스트를 `blood test --release --skip-tag vm-fuzz`로 단순화.
- `.github/workflows/ci.yml`: 6개 GitHub Actions Node-24 커밋 SHA 고정, `BLOOD_LINUX_SHA256` 직접 핀, `scripts/verify_graceful_drain.py` 및 외부 소비자 3종(`core_only`, `with_ops`, `ops_only`) 스모크 추가.

### Verified
- Linux x86-64 CI Run `51776079060`: `blood check` 통과, `blood lint` `0`건, `blood test` `123/123`, `blood test --release --skip-tag vm-fuzz` `122/122`, `idle SIGTERM graceful exit: exit=0`, 외부 소비자 3종(`lock`/`check`/`test`) 통과.
- 업스트림 이슈 등록: `anomalyco/blood#5534` (`v0.0.23` 및 `v0.0.22` 재현 확인, `members: [".", "ops"]` 루트 `caps` 오검사).

## [0.2.0] - 2026-12-25

### Added
- Principal 스코프 `Idempotency-Key` 미들웨어 (`core/src/idempotency.blood`):
  - 중복·비-UTF-8·bare CR·obs-fold·콜론 전 공백 헤더 거부(`400`).
  - `std.crypto.Sha256` 8바이트 LE 길이 접두 지문(`method`, `path`, `query`, 정규화 `Content-Type`, `body`) 및 `ct_eq_fixed` 비교(`422`).
  - `200..=299` 허용 목록 캐싱, `Idempotent-Replayed: true` 및 허용 목록 응답 헤더만 재생.
  - 초과 크기 `2xx` 응답용 경량 묘비(`TooLarge` -> 동일 지문 `409`, 상이 지문 `422`), 테넌트 격리 퇴거, `max_total_bytes`(8 MiB)·`max_entries_per_principal`(64) 상한, 단조 `token` ABA 방어.
  - `pkg/verify` 22조합(23상태) 전수 모델 체크 및 21개 신뢰 경계·엣지 테스트.
- `RequestCtx` 단일 락 진입(`begin_request`), 원자적 인증 컨텍스트(`set_auth_context`), 경량 조회(`principal_subject`, `principal_tenant_id`).
- `core/src/validate_fuzz_tests.blood` 분리로 `--release` 결정적 테스트 커버리지 `119/119` 확보.

### Changed
- `AuthGuard`: `sanitize_realm` 단일 스택 버퍼화, `401` `WWW-Authenticate` 헤더 초기화 시점 사전 계산, `match_static_token` 비트 연산 단순화, `AuthDecisionModel` 5상태(`31`개 상태) 전수 확장.
- `RateLimit`: `Global` 모드 미사용 `KeyedLimiter` `max_keys: 1` 축소, `.PrincipalTenant` 빈 `subject` `401` 거부.
- `examples/modular_app`: `pump.Idempotency` 연동, 실토큰+데모 혼합 및 `user_tok == admin_tok` 중복 차단.

## [0.1.0] - 2026-12-25

### Added
- Initial workspace scaffold targeting Blood `v0.0.22`.
- Hybrid architecture combining composable `http.App` middleware layers with an optional static module spine (`pump`).
- Optional observability and lifecycle extension package (`pump.ops`).
