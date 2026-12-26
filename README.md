<div align="center">

# pump

**Blood `v0.0.23`용 제로 할당 하이브리드 백엔드 라이브러리**

[![CI](https://github.com/mmmphyun/pump/actions/workflows/ci.yml/badge.svg)](https://github.com/mmmphyun/pump/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/mmmphyun/pump?label=release)](https://github.com/mmmphyun/pump/releases)
[![License: MIT](https://img.shields.io/github/license/mmmphyun/pump)](LICENSE)

[빠른 시작](#빠른-시작) · [예제](#예제) · [아키텍처](#아키텍처) · [패키지](#패키지-구성) · [벤치마크](#벤치마크) · [보안](SECURITY.md)

<b>한국어</b> | <a href="README.en.md">English</a>

</div>

> [!WARNING]
> **Blood(`v0.0.23`)는 1.0 이전 프리알파 언어이며, `std.crypto`·`pkg/tls`·`pkg/jwt`는 미감사 상태입니다.**
> 신뢰할 수 없는 프로덕션 트래픽을 Blood TLS나 내장 암호화로 직접 종단하지 마십시오. 상세 신뢰 경계와 운영 제약은 [SECURITY.md](SECURITY.md)를 참고하십시오.

`pump`는 Blood 기본 `pkg/http`의 HTTP/1.1·HTTP/2 리액터, 라우터, `@derive(http.Api)`를 다시 구현하지 않습니다. 컴파일 시점 `service`/`layer` 조합만으로 신뢰 경계 미들웨어, 선형 시간 입력 검증, OpenAPI `3.1.0` 생성, 테스트킷, 정적 다중 모듈 스파인을 얹는 구조입니다.

- **제로 할당 핫 패스.** 역할 검사(`Principal.has_role`), 요청 ID, `traceparent`·원시 헤더 프레이밍 스캔, 동시성 카운터, 준비성 플래그, 레이트리밋 대기 계산, 멱등성 키 검증을 `@budget(max_heap_allocs: 0)`로 검증했습니다.
- **컴파일 시점 의존성 주입.** 런타임 DI 컨테이너나 리플렉션 없이 `service`/`layer`로 조합합니다. `core`와 선택 패키지(`ops`, `auth_jwt`, `store_redis`)를 나눠 `.Env`·`.Stdio` 권한 상속을 막았습니다.
- **형식 검증과 실소켓 검증.** `AuthGuard`(`31`상태), `Idempotency`(`23`상태), `DrainState`(`5`상태 + `16`엣지 전수 루프), `ConcurrencyLimit`(`5`상태)을 `pkg/verify`로 확인하고, `SIGTERM` 인플라이트 드레인과 실제 `redis-server` Lua 실행까지 CI에서 검증합니다.
- **가볍고 빠른 단일 바이너리.** Linux x86-64 `--release` 전체 미들웨어 스택 서버가 `963K`(`0.94 MiB`)입니다. 동일 조건 단일 워커 Go `net/http`(`GOMAXPROCS=1`)보다 바이너리가 `6.3x` 작고 안정 RSS가 `4.5x` 낮습니다. ([CI Run `51904152169`](#벤치마크))
- **기계적 버전 동기화.** `scripts/verify_version_sync.py`가 `workspace.blood`와 `core/package.blood`를 단일 진실 원천으로 삼아 매니페스트, `VERSION` 상수, CI, 한/영 README, `CHANGELOG.md`의 버전 불일치를 차단합니다.

## 빠른 시작

Blood `v0.0.23`이 설치된 프로젝트에서 Git 태그로 필요한 패키지만 추가하십시오. 디렉터리 경로와 패키지 이름이 다르므로 `--name`을 함께 적어야 합니다.

```sh
blood pkg add github:mmmphyun/pump@v0.4.0 --path core --name pump
# 선택: 구조화 로그, Prometheus 메트릭, 실시간 드레인 실행기
blood pkg add github:mmmphyun/pump@v0.4.0 --path ops --name pump.ops
# 선택: JWT/JWS 인증기 (미감사 프리알파 pkg/jwt 기반)
blood pkg add github:mmmphyun/pump@v0.4.0 --path auth_jwt --name pump.jwt
# 선택: Redis 분산 멱등성·GCRA 레이트리밋·PING 프로브 (동기 블로킹 pkg/redis 기반)
blood pkg add github:mmmphyun/pump@v0.4.0 --path store_redis --name pump.redis
blood pkg lock
```

- 코어 `pump`만 쓰면 `.Env`·`.Stdio` 권한 없이 설치됩니다. `pump.ops`만 단독 추가해도 `Grant { via: ["pump.ops", "pump"], caps: [...] }` 선언 덕분에 같은 커밋의 형제 `pump`가 함께 해소됩니다.
- `http`와 `redis`가 모두 `tls`·`tls.io`에 의존하므로 `workspace.blood`와 소비자 매니페스트의 `grants`에는 두 항목을 한 번씩만 적어야 합니다. 중복 선언 시 `blood pkg lock`이 거부합니다.

## 예제

### 최소 API (FastAPI 스타일)

[`examples/minimal_api/src/main.blood`](examples/minimal_api/src/main.blood)는 `@derive(http.Api)`로 라우트를 만들고 `pump.Validator`와 `pump.build_openapi_31`을 결합한 예제입니다.

```blood
@derive(http.Api)
pub service Notes {
    @http.get(path: "/notes")
    fn list() -> Vec<Note>

    @http.get(path: "/notes/{id}")
    fn get(id: u64) -> Note fails { std.NotFound }

    @http.post(path: "/notes", status: 201)
    @http.body(note)
    fn create(note: NewNote) -> http.Response
}
```

- Blood `v0.0.23`의 `@derive(http.Api)`는 `Notes.Http.App`과 `Notes.Http.contract()`를 생성합니다.
- `pump.Validator`는 반사나 정규식 없이 선형 스캔으로 오류를 최대 `64`건 모으며 `pump.validation_problem`이 RFC 9457 `422` 응답을 반환합니다.
- **OpenAPI 3.1 스키마 한계:** `pkg/http`의 `EndpointContract`는 `response_type: str`와 `ParamContract.type_name: str` 이름만 노출합니다. `build_openapi_31`은 구조체 내부 필드의 JSON Schema까지는 자동 전개하지 않습니다.

### 다중 모듈 API (NestJS 스타일)

[`examples/modular_app/src/main.blood`](examples/modular_app/src/main.blood)는 `UsersTable`과 `TasksTable`을 `pump.mount_table`로 비중첩 `route_id` 범위에 정적 마운트하고 전체 보안·관측성·드레인 파이프라인을 조립합니다.

- 라우트 충돌 시 기동·컴파일 단계에서 `http.RouteConflict`로 즉시 실패합니다.
- `pump.merge_module_contracts`가 여러 도메인 모듈의 계약을 단일 OpenAPI `3.1.0` 문서로 병합합니다.
- `pump.ops.serve_with_drain`은 `DrainState`(`Starting -> Ready -> Draining -> Stopped`)와 `http.SignalCycle`을 묶어 `SIGTERM` 수신 즉시 `/readyz`를 `503`(`Cache-Control: no-store`)으로 전환하고 처리 중 요청을 마친 뒤 종료합니다.

### 분산 Redis 조합과 다중 프로브 체이닝

```blood
provide {
    pump.HealthProbe.AlwaysOk,
    pump.HealthProbe.AndFlag(db_ready_flag, "db-not-ready"),
    pump.redis.RedisHealthProbe(pump.redis.HealthConfig.basic("127.0.0.1", 6379u16)),
    pump.redis.RedisRateLimitStore(pump.redis.RateLimitConfig.basic("127.0.0.1", 6379u16)),
    pump.redis.RedisIdempotencyStore(pump.redis.Config.basic("127.0.0.1", 6379u16)),
    App,
    pump.IdempotencyWithStore(pump.IdempotencyConfig {}),
    pump.RateLimitWithStore(rl_cfg),
    pump.AuthGuard(auth_policy),
    pump.ConcurrencyLimit(pump.ConcurrencyLimitConfig {}),
    pump.HealthRoutes(drain_routes),
} {
    // serve_with_drain or TestClient
}
```

> [!NOTE]
> `pump.redis`가 사용하는 `pkg/redis`는 **동기 블로킹 I/O** 클라이언트입니다. 단일 워커 HTTP 리액터에서는 원격 Redis 왕복 시간 동안 이벤트 루프가 대기할 수 있으므로 저지연 로컬/LAN 환경이나 멀티워커 샤딩과 조합하십시오.

- 세 어댑터(`RedisIdempotencyStore`, `RedisRateLimitStore`, `RedisHealthProbe`)는 유계 `ClientPool`(기본 `8`개, 상한 `64`개)을 공유하며 `connect`·`eval`·`ping`·`close`를 `Mutex` 밖에서 실행합니다.
- `RedisRateLimitStore`는 Redis 서버 `TIME`과 원자적 GCRA Lua 스크립트로 동작하며, 서로 다른 정책이 같은 Redis를 공유할 때는 정책별로 `key_prefix`를 분리해야 합니다.
- `RedisHealthProbe`는 비인증 `/readyz` 폭주에 대비해 기본 `1000ms` TTL 캐시(상한 `5000ms`)와 이중 확인 `singleflight` 가드를 둡니다.

## 아키텍처

Blood의 `provide { Base, Inner, ..., Outer }` 블록은 오른쪽(`Outer`)부터 진입합니다. `pump` 권장 파이프라인 순서는 아래와 같습니다.

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {
  'primaryColor': '#4f46e5', 'primaryTextColor': '#ffffff',
  'primaryBorderColor': '#3730a3', 'lineColor': '#64748b',
  'mainBkg': '#f8fafc', 'clusterBkg': '#f1f5f9',
  'clusterBorder': '#cbd5e1', 'titleColor': '#0f172a',
  'textColor': '#1e293b', 'edgeLabelBackground': '#ffffff'
}}}%%
flowchart TB
    subgraph entry["1. 진입 · 관측"]
        direction LR
        requestId["RequestId"] --> traceCtx["TraceContext"] --> accessLog["AccessLog (ops)"] --> metrics["Metrics (ops)"]
    end
    subgraph transport["2. 전송 보안 · 정규화"]
        direction LR
        secHeaders["SecurityHeaders"] --> cors["Cors"] --> problemErrors["ProblemErrors"] --> bodyLimit["BodyLimit"]
    end
    subgraph trust["3. 가용성 · 신뢰 경계"]
        direction LR
        health["HealthRoutes"] --> concLimit["ConcurrencyLimit"] --> authGuard["AuthGuard"] --> rateLimit["RateLimit"] --> idempotency["Idempotency"]
    end
    subgraph routing["4. 라우팅 · 핸들러"]
        direction LR
        openApi["OpenApiRoute"] --> app["App / Router"]
    end
    entry --> transport --> trust --> routing
    classDef ops fill:#0f766e,stroke:#115e59,color:#ffffff
    classDef trustNode fill:#4f46e5,stroke:#3730a3,color:#ffffff
    classDef coreNode fill:#334155,stroke:#1e293b,color:#ffffff
    class accessLog,metrics ops
    class concLimit,authGuard,rateLimit,idempotency trustNode
    class requestId,traceCtx,secHeaders,cors,problemErrors,bodyLimit,health,openApi,app coreNode
```

- `RequestId`와 `TraceContext`를 `AccessLog` 바깥에 두면 `defer`로 슬롯이 비워지기 전에 `request_id`와 네이티브 `std.log.SpanContext`가 함께 남습니다.
- `ConcurrencyLimit`은 `HealthRoutes` 안쪽, `AuthGuard` 바깥 위치입니다. 과부하 중에도 `/healthz`·`/readyz` 프로브는 응답하고 초과 요청은 인증·검증 전에 `503` + `Retry-After`로 바로 걸러냅니다.
- 운영 환경에서는 `OpenApiRoute`를 `AuthGuard` 안쪽에 두고 `/healthz`·`/readyz`만 바깥에 배치합니다.
- `PrincipalSub`·`PrincipalTenant`·`Header` 기반 `RateLimit`은 반드시 `AuthGuard` 안쪽에 두어야 미인증 요청이 버킷이나 키 공간을 소모하지 못합니다.
- `ProblemErrors`는 `4xx`·`5xx` 정규화 시 `Allow`(`405`), `WWW-Authenticate`(`401`), `Retry-After`(`429`/`503`)와 `Cache-Control` 중 `no-store`만 허용 목록으로 보존해 드레인 중 `/readyz` `503` 응답의 프록시 캐싱을 막습니다.

## 패키지 구성

| 패키지 (경로) | 역할 | 추가 권한 |
|---|---|---|
| `pump` (`core/`) | `RequestCtx`, 검증기, 미들웨어, `AuthGuard`, `RateLimit`, `Idempotency`, 드레인·프로브, OpenAPI, `TestClient` | 없음 |
| `pump.ops` (`ops/`) | 접근 로그(`SpanContext`), Prometheus 메트릭, `serve_with_drain` 실시간 드레인 실행기 | `.Env`, `.Stdio` |
| `pump.jwt` (`auth_jwt/`) | `pkg/jwt` 기반 JWT/JWS·게이트웨이 `ApiKey` 인증기 (미감사 프리알파) | 없음 |
| `pump.redis` (`store_redis/`) | Redis 분산 멱등성·GCRA 레이트리밋·`PING` 준비성 프로브 (동기 블로킹) | 없음 |

> 기본 선언 권한 상한(`pump`, `pump.jwt`, `pump.redis`): `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` (`http` 매니페스트 상한).

## 신뢰 경계 요약

전체 불변식과 취약점 제보 절차는 [SECURITY.md](SECURITY.md)에서 확인할 수 있습니다.

| 영역 | 핵심 보장 |
|---|---|
| 인증·과부하 차단 | `401 -> 404/405 -> 403` 우선순위 강제, 락프리 `Atomic<u64>` 초과 즉시 `503 + Retry-After` |
| 추적·로그 마스킹 | `traceparent` 신규 `span_id` 발급·비정상 헤더 폐기, 민감 헤더·쿼리·본문 미기록 |
| 레이트리밋·멱등성 | 원시 헤더 검증·fail-closed `503`, `owner_id:token` Lua 펜싱, `NaN`/`Inf`/미래 `tat` 복구 |
| 드레인·준비성 | `DrainState` 단조 전이, 오류 문자열 은폐, Redis `PING` TTL 캐시·`singleflight` |
| 프레이밍·트랩·JWT | 비정상 `CL`/`TE`/헤더명 `400`, `5xx` 본문 제거, `alg: none` 차단·`leeway <= 300s` |

<details>
<summary>상세 신뢰 경계 및 검증 테스트 매핑 (9개 항목)</summary>

| 경계 | 핵심 보장 | 검증 수단 |
|---|---|---|
| 인증·인가 순서 | 비공개 라우트 미인증 요청은 미존재 경로라도 `401` 반환(`401 -> 404/405 -> 403`) | `pkg/verify` `31`상태 전수 탐색 ([`core/src/auth_tests.blood`](core/src/auth_tests.blood)) |
| 과부하 차단 | 락프리 `Atomic<u64>` 상한 초과 즉시 `503 + Retry-After`, `release_inflight_slot` 비공개화로 우회 차단 | `pkg/verify` `5`상태 + `PoolTasks` 병렬 경합 테스트 ([`core/src/concurrency_tests.blood`](core/src/concurrency_tests.blood)) |
| 분산 추적 (`TraceContext`) | `http.TraceContext` 재사용, 중복·손상·`> 128B` 헤더 폐기, 항상 서버 신규 `span_id` 발급, `Random` 실패 무트랩 폴백 | 단위·부정 테스트 + `AccessLog` `SpanContext` 연동 ([`core/src/trace_tests.blood`](core/src/trace_tests.blood), [`ops/src/access_log_tests.blood`](ops/src/access_log_tests.blood)) |
| 레이트리밋 (`RateLimit` / `pump.redis`) | `Header` 원시 스캔(중복·공백·비-HTAB CTL·`> 55B` `400`), `PrincipalTenant` 공백 `subject` `401`, `InMemory` 정책 불일치 `503`, Redis GCRA `replicate_commands()` + `NaN`/`Inf`/미래 `tat` 복구 | 단위·부정·루프백 RESP2·실서버 `redis-server` Lua 검증 ([`core/src/ratelimit_tests.blood`](core/src/ratelimit_tests.blood), [`store_redis/src/redis_ratelimit_tests.blood`](store_redis/src/redis_ratelimit_tests.blood), [`scripts/verify_redis_lua.py`](scripts/verify_redis_lua.py)) |
| 멱등성 (`Idempotency` / `pump.redis`) | Principal 스코프 키, SHA-256 지문 불일치 `422`, `InFlight` `409`, `ttl_ns == 0` fail-closed `503`, `owner_id:token` Lua 펜싱, `1 MiB` hex 사전 상한 | `pkg/verify` `23`상태 + 스파이·루프백·실서버 Lua 검증 ([`core/src/idempotency_tests.blood`](core/src/idempotency_tests.blood), [`store_redis/src/redis_idempotency_tests.blood`](store_redis/src/redis_idempotency_tests.blood)) |
| 드레인·준비성 | `DrainState` 단조 전이(`0->1`, `0->2`, `1->2`, `2->3`), `HealthProbe` 오류 문자열 은폐, `RedisHealthProbe` TTL 캐시·이중 확인 `singleflight` | `pkg/verify` + 실소켓 인플라이트 `SIGTERM` + 동시 `fork` `singleflight` 검증 ([`scripts/verify_graceful_drain.py`](scripts/verify_graceful_drain.py), [`store_redis/src/redis_health_tests.blood`](store_redis/src/redis_health_tests.blood)) |
| JWT 인증 (`pump.jwt`) | `Clock.wall()` Unix 초, `alg: none` 차단, `kid` 정확 일치, `leeway_secs <= 300`, 클레임 제어 문자 거부 | 단위·부정 테스트 ([`auth_jwt/src/jwt_auth_tests.blood`](auth_jwt/src/jwt_auth_tests.blood)) |
| 접근 로그 마스킹 | `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, `Proxy-Authorization`, 쿼리·본문 미기록 | `log.Ring` 통합 테스트 ([`ops/src/access_log_tests.blood`](ops/src/access_log_tests.blood)) |
| 프레이밍·트랩 방지 | 중복/빈 `Content-Length`, `CL+TE`, bare CR/LF, obs-fold, 비-`tchar` 이름 `400`; `5xx` 본문 제거 | 부정 테스트 + `std.Tape` 퍼즈 ([`core/src/middleware_tests.blood`](core/src/middleware_tests.blood), [`core/src/validate_fuzz_tests.blood`](core/src/validate_fuzz_tests.blood)) |

</details>

## 벤치마크

목표 임계치와 공정성 규칙은 [bench/TARGETS.md](bench/TARGETS.md), 실행 하네스는 [bench/run_bench.py](bench/run_bench.py), 전체 결과 표는 [bench/RESULTS.md](bench/RESULTS.md)에 있습니다. 아래 수치는 코드 커밋 `025c7e6`의 Linux x86-64 CI Run `51904152169` 실측값입니다.

### 결정적 지표 (하드웨어 무관, Blood `0.0.23` `--release`, CI Run `51904152169`)

| 아티팩트 | 크기 | 비고 |
|---|---:|---|
| `target/raw_http_bench_server` | `896K` | 순수 `pkg/http` 기준 서버 (`0.87 MiB`) |
| `target/pump_bench_server` | `963K` | 전체 `pump` 미들웨어 스택 (`0.94 MiB`, `+67K`) |
| `target/minimal_api` | `950K` | FastAPI 스타일 최소 예제 |
| `target/modular_app` | `1.1M` | NestJS 스타일 다중 모듈 + `TraceContext` + `ConcurrencyLimit` + `pump.ops` |
| `target/go_bench_server` | `5.89 MiB` | Go `1.26.12` `net/http` (`-trimpath -ldflags="-s -w"`, `GOMAXPROCS=1`) |

- Run `51904152169` 기준 검증: `pkg: 11 verified dependencies`, `blood check` 통과, `blood lint` `0`건, `blood test` `172/172`, `blood test --release --skip-tag vm-fuzz` `171/171`.
- 실환경 스모크: `PASS in-flight SIGTERM drain: readyz=503, inflight=201, exit=0`, `PASS live redis-server Lua verification`, 외부 소비자 5종(`core_only`, `with_ops`, `ops_only`, `with_jwt`, `with_redis`) 통과.

### 마이크로 벤치마크 (`blood bench -k bench_dispatch`, `-O3`, 공유 VM, CI Run `51904152169`)

| 벤치마크 | 중앙값 (ns/iter) | p95 (ns/iter) | Peak RSS |
|---|---:|---:|---:|
| `bench_middleware.bench_dispatch_bare_app` | `41.29` | `41.48` | `2.4 MiB` |
| `bench_middleware.bench_dispatch_pump_stack_401` | `871.2` | `885.1` | `2.4 MiB` |
| `bench_middleware.bench_dispatch_pump_stack_authed` | `937.9` | `975.4` | `2.4 MiB` |

### E2E 크로스 언어 벤치마크 (공유 VM 변동 포함, `ubuntu-latest` 4 vCPU, `concurrency=16`, `3` client procs, `0` errors, CI Run `51904152169`)

#### 크기 · 콜드 스타트 · 메모리

| 대상 | 배포 크기 | 콜드 스타트 | 안정 RSS | 비고 |
|---|---:|---:|---:|---|
| `pump` | `0.94 MiB` | `1.24 ms` | `2.92 MiB` | 단일 네이티브 바이너리 |
| `raw_pkg_http` | `0.87 MiB` | `1.23 ms` | `2.82 MiB` | 순수 `pkg/http` 기준선 |
| `go_net_http` | `5.89 MiB` | `2.44 ms` | `13.12 MiB` | `GOMAXPROCS=1` |
| `express_node` | `2.36 MiB`* | `98.68 ms` | `113.32 MiB` | `node_modules` 기준 |
| `fastapi_uvicorn` | `9.81 MiB`* | `251.95 ms` | `94.75 MiB` | 격리 `site-packages` 기준 |

`*` 런타임 본체를 제외한 의존성 디렉터리 크기.

#### 처리량 RPS (`p99` 지연)

| 대상 | S1 401 (p99) | S2 422 (p99) | S3 200 (p99) | S4 201 (p99) |
|---|---:|---:|---:|---:|
| `pump` | `61,064.0` (`0.41ms`) | `60,983.7` (`0.58ms`) | `66,999.0` (`0.36ms`) | `64,892.7` (`0.40ms`) |
| `raw_pkg_http` | `69,725.7` (`0.42ms`) | `67,483.7` (`0.39ms`) | `72,065.0` (`0.40ms`) | `68,551.0` (`0.37ms`) |
| `go_net_http` | `30,575.3` (`1.06ms`) | `26,491.7` (`1.28ms`) | `31,005.7` (`1.03ms`) | `25,786.7` (`1.30ms`) |
| `express_node` | `16,389.0` (`2.05ms`) | `10,171.7` (`3.58ms`) | `11,947.0` (`3.00ms`) | `11,775.7` (`2.97ms`) |
| `fastapi_uvicorn` | `4,159.0` (`5.32ms`) | `1,684.3` (`12.62ms`) | `2,350.3` (`7.79ms`) | `1,664.0` (`10.74ms`) |

<details>
<summary>전체 p50 / p95 / p99 상세 수치 보기</summary>

| 대상 | S1 401 (p50/p95/p99) | S2 422 (p50/p95/p99) | S3 200 (p50/p95/p99) | S4 201 (p50/p95/p99) |
|---|---:|---:|---:|---:|
| `pump` | `0.27/0.38/0.41ms` | `0.25/0.40/0.58ms` | `0.23/0.33/0.36ms` | `0.23/0.35/0.40ms` |
| `raw_pkg_http` | `0.19/0.35/0.42ms` | `0.20/0.35/0.39ms` | `0.20/0.34/0.40ms` | `0.19/0.34/0.37ms` |
| `go_net_http` | `0.51/0.93/1.06ms` | `0.59/1.07/1.28ms` | `0.51/0.91/1.03ms` | `0.61/1.11/1.30ms` |
| `express_node` | `0.91/1.70/2.05ms` | `1.44/2.69/3.58ms` | `1.20/2.31/3.00ms` | `1.24/2.48/2.97ms` |
| `fastapi_uvicorn` | `3.80/4.39/5.32ms` | `9.42/10.80/12.62ms` | `6.69/7.60/7.79ms` | `9.64/10.56/10.74ms` |

</details>

- `pump` vs `raw_pkg_http`: **RPS 4개 시나리오 모두 목표(`>= 85%`) 달성**(`S1 87.6%`, `S2 90.4%`, `S3 93.0%`, `S4 94.7%`). `p99` 지연은 `S1 0.97x`, `S3 0.90x`, `S4 1.07x`로 목표(`<= 1.2x`)를 통과했고, `S2`만 `1.51x`(`0.58ms` vs `0.39ms`)로 공유 VM 꼬리 지연 변동을 포함해 초과했습니다.
- `pump` vs `go_net_http` (`GOMAXPROCS=1`): 바이너리 `6.3x` 작음, 콜드 스타트 `1.97x` 빠름, RSS `4.5x` 낮음, RPS `2.00x`-`2.52x`.
- `pump` vs `express_node`: 콜드 스타트 `79.58x` 빠름, RSS `38.8x` 낮음, RPS `3.73x`-`6.00x`.
- `pump` vs `fastapi_uvicorn`: 콜드 스타트 `203.19x` 빠름, RSS `32.4x` 낮음, RPS `14.68x`-`39.00x`.

## 검증 명령

```sh
python3 scripts/verify_version_sync.py
blood check
blood lint
blood test
# VM 전용 `@tag("vm-fuzz")` 테스트를 제외한 릴리즈 네이티브 테스트
blood test --release --skip-tag vm-fuzz
blood bench -k bench_dispatch
```

기여 절차와 코딩 규칙은 [CONTRIBUTING.md](CONTRIBUTING.md), 변경 이력은 [CHANGELOG.md](CHANGELOG.md)에서 확인할 수 있습니다.

## 라이선스

[MIT](LICENSE) — Copyright (c) 2026 mmmphyun.
