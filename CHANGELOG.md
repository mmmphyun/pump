# Changelog

All notable changes to `pump` will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) within Blood pre-1.0 constraints.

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
