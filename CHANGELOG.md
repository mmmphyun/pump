# Changelog

All notable changes to `pump` will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) within Blood pre-1.0 constraints.

## [0.4.0] - 2026-12-26

### Added
- `core/src/concurrency.blood`: 락프리 `Atomic<u64>` 기반 `InflightCounter`, `ConcurrencyLimit`, `ConcurrencyLimitShared` 미들웨어 추가(`max_inflight == 0` 초기화 거부, `retry_after_secs == 0 -> 1` 클램프, 즉시 `503 + Retry-After`, `release_inflight_slot` 비공개화, `pkg/verify` 5상태 전수 검증, `@budget(max_heap_allocs: 0)` 검증, `std.tasks.PoolTasks` 병렬 경합 테스트).
- `core/src/ctx.blood` & `core/src/trace.blood`: `RequestCtx` 내 락프리 `has_trace` 플래그와 `RequestSlotState` 추가 및 `pkg/http`의 `http.TraceContext`를 재사용하는 W3C `traceparent` 미들웨어 구현(원시 헤더 1패스 스캔으로 중복·비정상·`> 128B` 거부, 항상 서버 신규 `span_id` 발급, CSPRNG 실패/all-zero 무트랩 폴백, `@budget(max_heap_allocs: 0)` 검증).
- `ops/src/access_log.blood`: `AccessLog`가 `pump.RequestCtx.trace_context()`를 `std.Log.log(..., span_ctx)`로 네이티브 연계(기존 민감 헤더·쿼리·본문 마스킹 유지).
- `core/src/ratelimit.blood`: 분산 레이트리밋 서비스 경계 `RateLimitScope`, `RateLimitPolicy`, `RateLimitStoreDecision`, `shareable service RateLimitStore`, `RateLimitStore.InMemory`, `RateLimitWithStore` 추가(헤더 이름 ASCII 소문자 정규화, 정책 불일치 fail-closed `503`).
- `store_redis/src/redis_common.blood`: `pump.redis` 공통 `VERSION`, 검증, 해시, 유계 `ClientPool`(`idle: Option<redis.Client>`, `active <= max_conns`, 기본 `8`, 상한 `64`) 및 락 밖 `EVAL`/`PING` 헬퍼 추출.
- `store_redis/src/redis_ratelimit.blood`: Redis 서버 `TIME` 기반 원자적 GCRA Lua 스크립트 `RedisRateLimitStore` 추가(`redis.replicate_commands()` 호환, `ARGV`·`tat` `NaN`/`Inf`/과도 미래값 위생 처리, `string.format('%.0f', ...)`, `MAX_GCRA_WINDOW_US = 10^15 us`, `1us`/`1M RPS` 클램프, 루프백 RESP2 테스트).
- `core/src/module.blood`: `shareable` `HealthProbe.Fail`, `HealthProbe.AndFlag`, `readiness_flag_*` 헬퍼(`@budget(max_heap_allocs: 0)`) 추가.
- `store_redis/src/redis_health.blood`: `PING` 기반 `RedisHealthProbe` 추가(안쪽 프로브 fail-fast 단락 평가, 기본 `1000ms` TTL 캐시·이중 확인 `singleflight`로 `/readyz` 증폭 DoS 차단, 고정 오류 문자열 은폐, 루프백 RESP2 테스트).
- `scripts/verify_version_sync.py`: `workspace.blood`(Blood 버전) 및 `core/package.blood`(`pump` 버전)를 단일 진실 원천으로 삼는 버전 동기화 자동 검증 게이트 추가 및 CI 연동.
- `scripts/verify_redis_lua.py`: 실제 `redis-server` 대상 `ACQUIRE_LUA`·`COMPLETE_LUA`·`ABORT_LUA`·`GCRA_LUA` 직접 `EVAL` 검증(`nan`/`inf`/`1e18`/`1e30`/`garbage` 독성 키 복구, `ARGV` 변조 차단, 펜싱 토큰 검증) 및 CI 연동.
- `README.en.md`: 영문 README 추가 및 상단 상호 언어 전환 링크 배치(`verify_version_sync.py` 영구 필수화).

### Changed
- `core`, `ops`, `auth_jwt`, `store_redis`, `bench/middleware_bench` 매니페스트 및 `pump`·`pump.ops`·`pump.jwt`·`pump.redis` `VERSION` 상수를 `0.4.0`으로 일괄 승격(기존 `pump`·`pump.ops` `0.1.0` 드리프트 해소 포함).
- `examples/modular_app`: `TraceContext`(`RequestId` 안쪽·`AccessLog` 바깥쪽) 및 `ConcurrencyLimit`(`HealthRoutes` 안쪽·`AuthGuard` 바깥쪽) 연동.
- `.github/workflows/ci.yml`: 외부 소비자 스모크(`core_only`, `with_ops`, `with_redis`)에 `v0.4.0` 신규 API 검증 확장, `verify_version_sync.py` 및 `verify_redis_lua.py` 필수 단계 추가.
- `README.md`: 오픈소스 표준 가독성 구조로 개편 및 `humanize-korean` 윤문 적용.
- `bench/RESULTS.md`, `bench/results.json`: Linux CI Run `51904152169` 실측 결과 반영.
- `bench/TARGETS.md`: `ConcurrencyLimit` `pkg/verify` 5상태 모델 추가.
- `SECURITY.md`: `ConcurrencyLimit`, `TraceContext`, `RateLimitStore`/`RedisRateLimitStore`, `RedisHealthProbe` 신뢰 경계 및 운영 제약 반영.

### Fixed
- `core/src/ratelimit.blood`: `RateLimitKey.Header` 원시 1패스 스캔으로 중복·비정상·공백·비-HTAB CTL·비-UTF-8 헤더 `400` 거부, `PrincipalSub` 공백 `401` 거부, `PrincipalTenant` 공백 `400` 거부.
- `store_redis/src/*_tests.blood`: 루프백 모의 서버 `defer`에 `mock_wake_accept(port)` 추가해 조기 실패 시 `Task.join` 교착 차단.

### Verified
- 코드 커밋 Linux x86-64 CI Run `51904152169` (`025c7e6`, Blood `0.0.23`, Go `1.26.12`): `pkg: 11 verified dependencies`, `blood check` 통과, `blood lint` `0`건, `blood test` `172/172`, `blood test --release --skip-tag vm-fuzz` `171/171`, `PASS in-flight SIGTERM drain: readyz=503, inflight=201, exit=0`, `PASS live redis-server Lua verification`, 외부 소비자 5종 통과, E2E 벤치마크 `0` errors(`pump` vs `raw_pkg_http` RPS: `S1 87.6%`, `S2 90.4%`, `S3 93.0%`, `S4 94.7%`; p99: `S1 0.97x`, `S2 1.51x`, `S3 0.90x`, `S4 1.07x`).
- 클린 컨텍스트 레드팀 감사 Pass 2 재검증(`9f8ed99c-10e4-4b23-8abd-5e72ba452765`): `VERDICT: PASS`.

## [0.3.0] - 2026-12-25

### Added
- `pump.jwt`(`auth_jwt/`): `pkg/jwt` 및 `std.sys.Clock.wall()` 기반 선택적 `JwtAuthenticator` 레이어 추가(`kid` 로테이션, `alg: none`·혼동 차단, `MAX_JWT_LEEWAY_SECS=300`, 클레임 제어 문자·앞뒤 공백 거부, 게이트웨이 `ApiKey` 헤더 지원).
- `core/src/idempotency.blood`: 공유 가능 서비스 경계 `IdempotencyStore`, `IdempotencyStore.InMemory`, `IdempotencyWithStore` 추가(`2xx`·`TooLarge` 완료 후 불필요한 `abort` 호출 생략).
- `pump.redis`(`store_redis/`): `pkg/redis` 기반 `RedisIdempotencyStore` 추가(직접 `layer` 소유 + `defer` 소켓 해제, `owner_id:token` 전역 펜싱, `Mutex` 밖 블로킹 I/O 분리, `ttl_ns==0` fail-closed `503`, `MAX_CACHED_BODY_BYTES_CAP=1 MiB` 및 hex 사전 상한, 응답 헤더 CTL·중복 차단, 루프백 RESP2 통합 테스트).
- `ops/src/runner.blood`: `http.SignalCycle` 연동으로 시그널 감지 즉시 `DrainState`를 `Draining`으로 전환하고 처리 중 요청 동안 `/readyz 503`을 보장하는 실시간 드레인 실행기 구현.
- `scripts/verify_graceful_drain.py`: 인플라이트 요청 처리 중 `SIGTERM` 수신 시 `/readyz 503`(RFC 9457, `Cache-Control: no-store`) 전환 및 기존 요청 `201` 완료·`exit=0` 실소켓 검증 추가.
- `bench/baselines/go_app/`: Go `net/http` 단일 워커(`GOMAXPROCS=1`) S1-S4 비교군 추가(헬스 `GET`/`HEAD` 한정 우회, `MaxBytesError` `413`, UTF-8 스칼라 길이 검증).
- `.github/workflows/ci.yml`: 외부 소비자 스모크 5종(`core_only`, `with_ops`, `ops_only`, `with_jwt`, `with_redis`), Go 비교군 빌드, `--client-procs 3` 및 `p50`/`p95`/`p99` 지연 출력 연동.

### Changed
- 워크스페이스 Blood 툴체인을 `v0.0.22`에서 `v0.0.23`으로 업그레이드하고 `core`, `ops`, `auth_jwt`, `store_redis` 패키지 버전을 `0.3.0`으로 상향.
- `examples/minimal_api`: `v0.0.23` `@derive(http.Api)` 변경에 맞춰 `Notes.Http.App`·`Notes.Http.contract()`로 갱신하고 `404`/`422`/`503` 부정 테스트 보강.
- 핫 패스 최적화(`SecurityHeaders` 사전 포맷 단일 복사, `RequestCtx.Slot` `has_principal` 원자 플래그, `RequestId` 스택 포맷, `AuthGuard` 무할당 `view str`): Linux 마이크로 벤치마크 `pump_stack_401` `1472.3 -> 548.2 ns`(`2.69x`), `pump_stack_authed` `1611.5 -> 604.6 ns`(`2.67x`) 단축.
- `check_body_limit` 원시 슬라이스 단일 패스 파싱 및 `TE`·`CL` 대칭 가드 강화, `normalize_content_type` `raw_header_bounds` 재사용, `filter_replay_headers` `next_raw_header_line` 재사용.

### Fixed
- `core/src/problem.blood`: `ProblemErrors`가 `4xx`·`5xx` 정규화 시 `Cache-Control: no-store`를 제거하던 버그 수정(인플라이트 `SIGTERM` 실소켓 검증에서 발견; `"no-store"` 허용 목록만 보존).
- `core/src/idempotency.blood`: `IdempotencyStore.InMemory`의 `policy.ttl_ns == 0` fail-open 누락을 `Unavailable503` fail-closed 및 `complete` 조기 반환으로 수정.
- `ops/src/runner.blood`: `compile_app`·`SignalCycle.open` 완료 전 `Ready` 조기 노출 방지 및 태스크 취소 시 정상 드레인 전이.
- `examples/minimal_api/src/main.blood`: `build_spec` 문서 주석 `Notes.contract()` -> `Notes.Http.contract()` 정정.
- `.gitignore`: `!.env.example`, `*.p12`, `*.pfx`, `*.jks` 패턴 보강.

### Verified
- Linux x86-64 CI Run `51790613937` (Blood `0.0.23`, Go `1.26.12`): `pkg: 11 verified dependencies`, `blood check` 통과, `blood lint` `0`건, `blood test` `144/144`, `blood test --release --skip-tag vm-fuzz` `143/143`, `PASS in-flight SIGTERM drain: readyz=503, inflight=201, exit=0`, 외부 소비자 5종 통과, 5개 비교군 E2E 벤치마크 완료(`0` errors).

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
