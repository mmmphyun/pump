# pump

Blood `v0.0.23`용 제로 할당 하이브리드 백엔드 라이브러리.

`pump`는 `pkg/http`의 HTTP/1.1·HTTP/2 리액터, 라우터, `@derive(http.Api)`를 중복 구현하지 않고, 그 위에 컴파일 시점 `service`/`layer` 조합으로 신뢰 경계 미들웨어·입력 검증·OpenAPI 3.1·테스트킷·선택적 정적 모듈 스파인을 얹는다.

> [!WARNING]
> Blood(`v0.0.23`)는 1.0 이전 프리알파 언어이며, 내장 암호화·TLS(`std.crypto`, `pkg/tls`, `pkg/jwt`)는 **미감사(unaudited)** 상태입니다. 신뢰되지 않은 프로덕션 트래픽을 Blood TLS나 내장 암호화 구현으로 직접 종단하지 마십시오. 또한 `pump.redis`가 사용하는 `pkg/redis`는 **동기 블로킹 I/O** 클라이언트이므로 단일 워커 HTTP 리액터에서 원격 Redis 왕복 시간 동안 이벤트 루프가 대기할 수 있습니다. 상세 신뢰 경계는 [SECURITY.md](SECURITY.md)를 참고하십시오.

## 아키텍처

Blood의 `provide { Base, Inner, ..., Outer }` 블록은 오른쪽(`Outer`)부터 진입한다. `pump`의 권장 파이프라인 순서는 다음과 같다.

```mermaid
flowchart LR
    Req["HTTP Request"] --> RequestId["RequestId"]
    RequestId --> AccessLog["AccessLog (pump.ops)"]
    AccessLog --> Metrics["Metrics (pump.ops)"]
    Metrics --> SecurityHeaders["SecurityHeaders"]
    SecurityHeaders --> Cors["Cors"]
    Cors --> ProblemErrors["ProblemErrors"]
    ProblemErrors --> BodyLimit["BodyLimit"]
    BodyLimit --> HealthRoutes["HealthRoutes (/healthz, /readyz)"]
    HealthRoutes --> AuthGuard["AuthGuard (401 -> 404/405 -> 403)"]
    AuthGuard --> RateLimit["RateLimit (PrincipalSub)"]
    RateLimit --> Idempotency["Idempotency / IdempotencyWithStore"]
    Idempotency --> OpenApiRoute["OpenApiRoute (/openapi.json)"]
    OpenApiRoute --> App["App / Module Router"]
```

- `RequestId`를 `AccessLog` 바깥에 두어 종료 시 `defer RequestCtx.clear()`가 실행되기 전에 `AccessLog`가 `request_id`를 기록하도록 보장한다.
- 운영 환경 기본값으로 `OpenApiRoute`를 `AuthGuard` 안쪽에 배치한다(`examples/modular_app/src/main.blood`). `/healthz`·`/readyz`만 프로브용으로 바깥에 둔다.
- `PrincipalSub`/`PrincipalTenant` 기반 `RateLimit`은 반드시 `AuthGuard` 안쪽에 배치해 미인증 요청이 사용자 버킷을 소모하지 못하도록 막는다.
- `ProblemErrors`는 `4xx`·`5xx` 정규화 시 `Cache-Control: no-store` 허용 목록만 보존해 드레인 중 `/readyz` `503` 응답이 캐시되지 않도록 보장한다.

## 패키지 구성 및 권한 상한 (`caps`)

| 패키지 | 경로 | 역할 | 선언 `caps` |
|---|---|---|---|
| `pump` | `core/` | `RequestCtx`, `Validator`, `ProblemErrors`, `RequestId`, `SecurityHeaders`, `Cors`, `BodyLimit`, `AuthGuard`, `RateLimit`, `Idempotency`, `IdempotencyStore`, `IdempotencyWithStore`, `DrainState`, `HealthRoutes`, `mount_table`, `build_openapi_31`, `TestClient` | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` (`http` 매니페스트 상한 반영) |
| `pump.ops` | `ops/` | `AccessLog`(민감 헤더 마스킹), `Metrics`(`pkg/metrics`), `serve_with_drain`(`http.SignalCycle` 실시간 드레인) | `pump` 상한 + `.Env`, `.Stdio` (`log` 매니페스트 상한 반영) |
| `pump.jwt` | `auth_jwt/` | `JwtAuthenticator`(`pkg/jwt` + `std.sys.Clock.wall()`, `kid` 로테이션, 게이트웨이 `ApiKey` 헤더) | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` |
| `pump.redis` | `store_redis/` | `RedisIdempotencyStore`(`pkg/redis` 동기 클라이언트, Lua `EVAL` + `owner_id:token` 펜싱, fail-closed `503`) | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` |

`core/`를 루트와 분리하여 코어 `pump`만 사용하는 애플리케이션이 `.Env`·`.Stdio` 권한을 상속하지 않도록 격리했다. `pump.jwt`와 `pump.redis` 역시 선택 패키지로 분리했다.

## 설치 (`blood pkg add`)

Blood `v0.0.23`이 설치된 프로젝트에서 Git 태그로 추가한다. 하위 폴더 경로와 패키지 이름이 다르므로 `--name`을 명시해야 한다.

```sh
blood pkg add github:mmmphyun/pump@v0.3.0 --path core --name pump
# 선택: 구조화 로그, Prometheus 메트릭, 실시간 드레인 실행기
blood pkg add github:mmmphyun/pump@v0.3.0 --path ops --name pump.ops
# 선택: JWT/JWS 인증기 (미감사 프리알파 pkg/jwt 기반)
blood pkg add github:mmmphyun/pump@v0.3.0 --path auth_jwt --name pump.jwt
# 선택: Redis 분산 멱등성 저장소 (동기 블로킹 pkg/redis 기반)
blood pkg add github:mmmphyun/pump@v0.3.0 --path store_redis --name pump.redis
blood pkg lock
```

- 코어 `pump`만 사용하면 `.Env`·`.Stdio` 권한 없이 설치되며, `pump.ops` 단독 추가 시 `Grant { via: ["pump.ops", "pump"], caps: [...] }`로 형제 `pump`가 동일 커밋에서 전이 해소된다.
- `http`와 `redis`가 모두 `tls`·`tls.io`에 의존할 때 `workspace.blood`·소비자 매니페스트의 `grants`에는 `tls`와 `tls.io`를 한 번씩만 선언한다(`Grant { via: ["http", "tls"], ... }`, `Grant { via: ["http", "tls.io"], ... }`). 중복 선언 시 `blood pkg lock`이 `'grants' names 'tls' twice` 오류로 거부한다.

## 빠른 시작

### 1. FastAPI형 최소 API ([examples/minimal_api/src/main.blood](examples/minimal_api/src/main.blood))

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

- Blood `v0.0.23`의 `@derive(http.Api)`는 `Notes.Http.App`과 `Notes.Http.contract()`를 생성한다(`v0.0.22`의 `Notes.App`/`Notes.contract()`에서 변경됨).
- `pump.Validator`가 무반사·무정규식·무트랩 선형 스캔으로 입력 오류를 최대 `64`건 누적하고 `pump.validation_problem`으로 RFC 9457 `422` 응답을 반환한다.
- `pump.build_openapi_31(cfg, [Notes.Http.contract()])`가 `std.json.Writer` 전용 이스케이프로 OpenAPI `3.1.0` JSON을 생성한다.
- **OpenAPI 3.1 스키마 한계:** `pkg/http`의 `EndpointContract`는 `response_type: str`와 `ParamContract.type_name: str` 이름만 노출하며 구조체 필드 스키마를 제공하지 않는다. 따라서 `build_openapi_31`은 경로·메서드·파라미터 메타데이터를 생성하되 별도 수동 DSL 없이 구조체 내부 필드 JSON Schema를 자동 전개하지 않는다.

### 2. NestJS형 다중 모듈 API ([examples/modular_app/src/main.blood](examples/modular_app/src/main.blood))

- `UsersTable`·`TasksTable`이 `http.ApiTable`을 구현하고 `pump.mount_table`로 비중첩 `route_id` 범위에 정적 마운트된다.
- 경로 충돌은 기동·라우터 컴파일 시 `http.RouteConflict`로 즉시 실패한다.
- `pump.merge_module_contracts`가 다중 모듈 계약을 단일 OpenAPI `3.1.0` 문서로 병합한다.
- `pump.ops.serve_with_drain`이 `DrainState`(`Starting -> Ready -> Draining -> Stopped`)와 `http.SignalCycle`을 연동해 시그널 감지 즉시 `Draining`으로 전환하고, 처리 중 요청 완료 전까지 `/readyz`가 `503`(`Cache-Control: no-store`)을 반환한다.

## 신뢰 경계 불변식

| 경계 | 보장 내용 | 검증 수단 |
|---|---|---|
| 인증·인가 순서 | 비공개 라우트 미인증 요청은 미존재 경로라도 `401` 반환(`401 -> 404/405 -> 403`) | `pkg/verify` 31상태 전수 탐색 (`core/src/auth_tests.blood`) |
| JWT 인증 (`pump.jwt`) | `Clock.wall()` Unix 초 전용, `alg: none`·혼동 차단, `kid` 정확 일치, `leeway_secs <= 300`, 클레임 제어 문자·앞뒤 공백 거부(`AuthGuard` 경유 시 `MAX_CREDENTIAL_LEN=4096` 선적용) | 단위·부정 테스트 (`auth_jwt/src/jwt_auth_tests.blood`) |
| 멱등성 제어 (`pump` / `pump.redis`) | Principal 스코프 `Idempotency-Key`, SHA-256 지문 불일치 `422`, `InFlight` `409`, `2xx` 허용 목록 재생, `ttl_ns==0` fail-closed `503`, `IdempotencyWithStore` 완료 시 `abort` 생략; `pump.redis`는 `owner_id:token` Lua 펜싱·락 외부 I/O·`1 MiB` hex 사전 상한·헤더 CTL 및 중복 차단 | `pkg/verify` 22조합(23상태), 단위·스파이·루프백 RESP2 통합 테스트 (`core/src/idempotency_tests.blood`, `store_redis/src/redis_idempotency_tests.blood`) |
| 드레인 상태 머신 | 락프리 `Atomic<u8>` 단조 전이(`0->1`, `0->2`, `1->2`, `2->3`만 허용), `SignalCycle` 시그널 즉시 `Draining`, `ProblemErrors` `Cache-Control: no-store` 보존 | `pkg/verify` 전수 탐색 + 실소켓 인플라이트 `SIGTERM` 검증 (`scripts/verify_graceful_drain.py`) |
| 컨텍스트 격리 | 비-`shareable` `RequestCtx`, `has_principal` 원자 플래그, 진입·종료 `defer` 정리 | 단위·통합 테스트 (`core/src/ctx_tests.blood`, `core/src/middleware_tests.blood`) |
| 프레이밍·헤더 방어 | 중복·빈 `Content-Length`, `CL+TE`, 비-chunked `TE`, bare CR/LF, 내부 빈 줄, 비-`tchar` 헤더명 -> `400`; `5xx` 본문 제거 | 부정 테스트 (`core/src/middleware_tests.blood`, `core/src/problem_tests.blood`) |
| 민감 정보 마스킹 | `AccessLog`는 `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, `Proxy-Authorization` 및 쿼리·본문 미기록 | `log.Ring` 통합 테스트 (`ops/src/access_log_tests.blood`) |
| 트랩 방지 | 비신뢰 입력에서 무검증 `v[i]`·오버플로·비경계 UTF-8 슬라이싱 금지 | `std.Tape` 속성 퍼즈 (`core/src/validate_fuzz_tests.blood`) |

## 벤치마크 요약

상세 목표와 공정성 규칙은 [bench/TARGETS.md](bench/TARGETS.md), 실행 하네스는 [bench/run_bench.py](bench/run_bench.py), 전체 Linux x86-64 CI 결과 표는 [bench/RESULTS.md](bench/RESULTS.md)에 있다.

### 결정적 지표 (하드웨어 무관, Blood `0.0.23` `--release`, Linux x86-64 CI Run `51790613937`)

| 아티팩트 | Linux x86-64 크기 | 비고 |
|---|---:|---|
| `target/raw_http_bench_server` | `896K` (`0.87 MiB`) | 순수 `pkg/http` 기준 서버 |
| `target/pump_bench_server` | `959K` (`0.94 MiB`) | 전체 `pump` 미들웨어 스택 (`+63K`) |
| `target/minimal_api` | `950K` | FastAPI형 최소 예제 |
| `target/modular_app` | `1.1M` | NestJS형 다중 모듈 + `Idempotency` + `pump.ops` 예제 |
| `target/go_bench_server` | `5.89 MiB` | Go `1.26.12` `net/http` (`-trimpath -ldflags="-s -w"`, `GOMAXPROCS=1`) |

- 테스트 검증(CI Run `51790613937`): `pkg: 11 verified dependencies`, `blood check` 통과, `blood lint` 워크스페이스 `0`건, `blood test` `144/144` 통과, `blood test --release --skip-tag vm-fuzz` `143/143` 통과.
- 추가 실환경 스모크(CI Run `51790613937`): `modular_app` 기동 차단·라이브 엔드포인트·인플라이트 `SIGTERM` 드레인(`readyz=503, inflight=201, exit=0`), 외부 소비자 5종(`core_only`, `with_ops`, `ops_only`, `with_jwt`, `with_redis`) `lock`/`check`/`test` 통과.
- 핫 패스 제로 할당: `Principal.has_role`, `Validator` 유효 경로, `is_valid_request_id`, `is_blank_header_value`, `retry_after_secs_ceil`, `can_transition_drain`, `MountRange.contains`, `is_valid_idempotency_key`, `check_body_limit`에 `@budget(max_heap_allocs: 0)` 검증 적용.

### 마이크로 벤치마크 (`blood bench -k bench_dispatch`, `-O3`, 공유 VM, Linux x86-64 CI Run `51790613937`)

| 벤치마크 | 중앙값 (ns/iter) | p95 (ns/iter) | Peak RSS |
|---|---:|---:|---:|
| `bench_middleware.bench_dispatch_bare_app` | `26.55` | `26.70` | `2.4 MiB` |
| `bench_middleware.bench_dispatch_pump_stack_401` | `548.2` | `552.2` | `2.4 MiB` |
| `bench_middleware.bench_dispatch_pump_stack_authed` | `604.6` | `624.8` | `2.4 MiB` |

- `v0.2.1`(Blood `0.0.22`, Run `51776079060`) 대비 6계층 미들웨어 디스패치가 `401` `1472.3 -> 548.2 ns`(`2.69x` 단축), `authed` `1611.5 -> 604.6 ns`(`2.67x` 단축)로 개선됐다.

### E2E 크로스 언어 벤치마크 (공유 VM 변동 포함, `ubuntu-latest` 4 vCPU, `Linux-7.0.0-1024-azure-x86_64-with-glibc2.43`, `concurrency=16`, `3` client procs, `0` errors, CI Run `51790613937`)

| 대상 | 배포 크기 | 콜드 스타트 중앙값 | 안정 RSS | S1 401 RPS (p50/p95/p99) | S2 422 RPS (p50/p95/p99) | S3 200 RPS (p50/p95/p99) | S4 201 RPS (p50/p95/p99) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `pump` | `0.94 MiB` | `1.27 ms` | `2.92 MiB` | `36,317.3` (`0.43/0.58/0.65ms`) | `35,127.0` (`0.43/0.64/1.09ms`) | `40,150.0` (`0.39/0.54/0.63ms`) | `36,596.0` (`0.44/0.57/0.63ms`) |
| `raw_pkg_http` | `0.87 MiB` | `1.23 ms` | `2.84 MiB` | `43,397.7` (`0.38/0.52/0.57ms`) | `48,878.0` (`0.31/0.45/0.51ms`) | `45,271.3` (`0.36/0.47/0.61ms`) | `49,562.7` (`0.31/0.44/0.50ms`) |
| `go_net_http` | `5.89 MiB` | `2.51 ms` | `13.33 MiB` | `19,658.7` (`0.81/1.44/1.57ms`) | `16,689.0` (`0.95/1.72/1.88ms`) | `19,847.7` (`0.80/1.43/1.56ms`) | `16,722.3` (`0.94/1.71/1.87ms`) |
| `express_node` | `2.36 MiB`* | `112.32 ms` | `119.31 MiB` | `10,608.3` (`1.40/2.67/3.09ms`) | `7,153.0` (`2.14/3.78/4.99ms`) | `8,862.3` (`1.63/3.19/3.86ms`) | `7,802.3` (`1.91/3.28/4.62ms`) |
| `fastapi_uvicorn` | `9.81 MiB`* | `267.77 ms` | `83.37 MiB` | `3,402.0` (`4.71/5.17/5.64ms`) | `1,456.3` (`10.95/12.04/13.13ms`) | `1,899.0` (`8.31/9.72/10.47ms`) | `1,324.7` (`11.94/13.31/14.27ms`) |

`*` 런타임 본체를 제외한 의존성 디렉터리 크기(`node_modules` / 격리 `site-packages`).

- `pump` vs `raw_pkg_http`: **목표 미달 항목 포함(공유 VM 단발 측정).** `S3`는 RPS `88.7%`, `p99 1.03x`로 통과했고 `S1`은 `p99 1.14x`를 통과했으나 RPS `83.7%`로 목표(`>= 85%`)에 근소 미달했다. `S2`(`71.9%`, 오버헤드 `28.1%`, `p99 2.14x`)와 `S4`(`73.8%`, 오버헤드 `26.2%`, `p99 1.26x`)는 `POST` 본문·검증 경로의 미들웨어 오버헤드와 공유 VM 변동으로 목표(`>= 85%` RPS, `<= 1.2x` p99) 및 [bench/TARGETS.md](bench/TARGETS.md)의 `> 25%` 구조 개선 기준을 초과했으며 `v0.3.0` 이후 POST 경로 프로파일링 과제로 추적한다.
- `pump` vs `go_net_http` (`GOMAXPROCS=1`): 단일 바이너리 `6.3x` 작음(`0.94` vs `5.89 MiB`), 콜드 스타트 `1.98x` 빠름, 안정 RSS `4.6x` 낮음, RPS `1.85x`-`2.19x`.
- `pump` vs `fastapi_uvicorn`: 콜드 스타트 `210.84x` 빠름, 안정 RSS `28.6x` 낮음, RPS `10.68x`-`27.63x`.
- `pump` vs `express_node`: 콜드 스타트 `88.44x` 빠름, 안정 RSS `40.9x` 낮음, RPS `3.42x`-`4.91x`.

## 검증 명령

```sh
blood check
blood lint
blood test
# VM 전용 `@tag("vm-fuzz")` 테스트를 제외한 릴리즈 네이티브 테스트
blood test --release --skip-tag vm-fuzz
blood bench -k bench_dispatch
```

## 라이선스

[MIT](LICENSE) — Copyright (c) 2026 mmmphyun.
