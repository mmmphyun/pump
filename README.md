# pump

Blood `v0.0.22`용 제로 할당 하이브리드 백엔드 라이브러리.

`pump`는 `pkg/http`의 HTTP/1.1·HTTP/2 리액터, 라우터, `@derive(http.Api)`를 중복 구현하지 않고, 그 위에 컴파일 시점 `service`/`layer` 조합으로 신뢰 경계 미들웨어·입력 검증·OpenAPI 3.1·테스트킷·선택적 정적 모듈 스파인을 얹는다.

> [!WARNING]
> Blood(`v0.0.22`)는 1.0 이전 프리알파 언어이며, 내장 암호화·TLS(`std.crypto`, `pkg/tls`, `pkg/jwt`)는 **미감사(unaudited)** 상태입니다. 신뢰되지 않은 프로덕션 트래픽을 Blood TLS나 내장 암호화 구현으로 직접 종단하지 마십시오. 상세 신뢰 경계는 [SECURITY.md](SECURITY.md)를 참고하십시오.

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
    RateLimit --> OpenApiRoute["OpenApiRoute (/openapi.json)"]
    OpenApiRoute --> App["App / Module Router"]
```

- `RequestId`를 `AccessLog` 바깥에 두어 종료 시 `defer RequestCtx.clear()`가 실행되기 전에 `AccessLog`가 `request_id`를 기록하도록 보장한다.
- 운영 환경 기본값으로 `OpenApiRoute`를 `AuthGuard` 안쪽에 배치한다(`examples/modular_app/src/main.blood`). `/healthz`·`/readyz`만 프로브용으로 바깥에 둔다.
- `PrincipalSub`/`PrincipalTenant` 기반 `RateLimit`은 반드시 `AuthGuard` 안쪽에 배치해 미인증 요청이 사용자 버킷을 소모하지 못하도록 막는다.

## 패키지 구성 및 권한 상한 (`caps`)

| 패키지 | 경로 | 역할 | 선언 `caps` |
|---|---|---|---|
| `pump` | `core/` | `RequestCtx`, `Validator`, `ProblemErrors`, `RequestId`, `SecurityHeaders`, `Cors`, `BodyLimit`, `AuthGuard`, `RateLimit`, `DrainState`, `HealthRoutes`, `mount_table`, `build_openapi_31`, `TestClient` | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` (`http` 매니페스트 상한 반영) |
| `pump.ops` | `ops/` | `AccessLog`(민감 헤더 마스킹), `Metrics`(`pkg/metrics`), `serve_with_drain` | `pump` 상한 + `.Env`, `.Stdio` (`log` 매니페스트 상한 반영) |

`core/`를 루트와 분리하여 코어 `pump`만 사용하는 애플리케이션이 `.Env`·`.Stdio` 권한을 상속하지 않도록 격리했다.

## 설치 (`blood pkg add`)

Blood `v0.0.22`가 설치된 프로젝트에서 Git 태그로 추가한다.

```sh
blood pkg add github:mmmphyun/pump@v0.1.0 --path core
# 선택: 구조화 로그, Prometheus 메트릭, 우아한 종료 러너
blood pkg add github:mmmphyun/pump@v0.1.0 --path ops
blood pkg lock
```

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

- `pump.Validator`가 무반사·무정규식·무트랩 선형 스캔으로 입력 오류를 최대 `64`건 누적하고 `pump.validation_problem`으로 RFC 9457 `422` 응답을 반환한다.
- `pump.build_openapi_31(cfg, [Notes.contract()])`가 `std.json.Writer` 전용 이스케이프로 OpenAPI `3.1.0` JSON을 생성한다.

### 2. NestJS형 다중 모듈 API ([examples/modular_app/src/main.blood](examples/modular_app/src/main.blood))

- `UsersTable`·`TasksTable`이 `http.ApiTable`을 구현하고 `pump.mount_table`로 비중첩 `route_id` 범위에 정적 마운트된다.
- 경로 충돌은 기동·라우터 컴파일 시 `http.RouteConflict`로 즉시 실패한다.
- `pump.merge_module_contracts`가 다중 모듈 계약을 단일 OpenAPI `3.1.0` 문서로 병합한다.
- `pump.ops.serve_with_drain`이 `DrainState`(`Starting -> Ready -> Draining -> Stopped`)와 `http.serve_on_signals`를 연동한다.

## 신뢰 경계 불변식

| 경계 | 보장 내용 | 검증 수단 |
|---|---|---|
| 인증·인가 순서 | 비공개 라우트 미인증 요청은 미존재 경로라도 `401` 반환(`401 -> 404/405 -> 403`) | `pkg/verify` 19상태 전수 탐색 (`core/src/auth_tests.blood`) |
| 드레인 상태 머신 | 락프리 `Atomic<u8>` 단조 전이(`0->1`, `0->2`, `1->2`, `2->3`만 허용) | `pkg/verify` 전수 탐색 (`core/src/module_tests.blood`) |
| 컨텍스트 격리 | 비-`shareable` `RequestCtx`, 진입·종료 `defer` 정리 | 단위·통합 테스트 (`core/src/ctx_tests.blood`, `core/src/middleware_tests.blood`) |
| 프레이밍·헤더 방어 | 중복 `Content-Length`, `CL+TE`, bare CR, obs-fold, 콜론 앞 공백 -> `400`; `5xx`는 `application/problem+json` 위장 포함 항상 본문 제거 | 부정 테스트 (`core/src/middleware_tests.blood`, `core/src/problem_tests.blood`) |
| 민감 정보 마스킹 | `AccessLog`는 `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, `Proxy-Authorization` 및 쿼리·본문 미기록 | `log.Ring` 통합 테스트 (`ops/src/access_log_tests.blood`) |
| 트랩 방지 | 비신뢰 입력에서 무검증 `v[i]`·오버플로·비경계 UTF-8 슬라이싱 금지 | `std.Tape` 속성 퍼즈 (`core/src/validate_tests.blood`) |

## 벤치마크 요약

상세 목표와 공정성 규칙은 [bench/TARGETS.md](bench/TARGETS.md), 실행 하네스는 [bench/run_bench.py](bench/run_bench.py), 전체 Linux x86-64 CI 결과 표는 [bench/RESULTS.md](bench/RESULTS.md)에 있다.

### 결정적 지표 (하드웨어 무관, Blood `0.0.22` `--release`, Linux x86-64 CI Run `51742486971`)

| 아티팩트 | Linux x86-64 크기 | 비고 |
|---|---:|---|
| `target/raw_http_bench_server` | `825K` (`0.80 MiB`) | 순수 `pkg/http` 기준 서버 |
| `target/pump_bench_server` | `888K` (`0.87 MiB`) | 전체 `pump` 미들웨어 스택 (`+63K`) |
| `target/minimal_api` | `884K` (`0.86 MiB`) | FastAPI형 최소 예제 |
| `target/modular_app` | `1008K` (`0.98 MiB`) | NestJS형 다중 모듈 + `pump.ops` 예제 |

- 테스트 검증(CI Run `51742486971`): `blood check` 통과, `blood lint` 워크스페이스 `0`건, `blood test` `93/93` 통과, `blood test --release`(VM 전용 `std.Tape` 제외) `82/82` 통과.
- 핫 패스 제로 할당: `Principal.has_role`, `Validator` 유효 경로, `is_valid_request_id`, `is_blank_header_value`, `retry_after_secs_ceil`, `can_transition_drain`, `MountRange.contains`에 `@budget(max_heap_allocs: 0)` 검증 적용.

### 마이크로 벤치마크 (`blood bench -k bench_dispatch`, `-O3`, Linux x86-64 CI Run `51742486971`)

| 벤치마크 | 중앙값 (ns/iter) | p95 (ns/iter) | Peak RSS |
|---|---:|---:|---:|
| `pump.bench_dispatch_bare_app` | `26.80` | `27.39` | `2.4 MiB` |
| `pump.bench_dispatch_pump_stack_401` | `941.6` | `1002.6` | `2.4 MiB` |
| `pump.bench_dispatch_pump_stack_authed` | `998.2` | `1003.8` | `2.4 MiB` |

### E2E 크로스 언어 벤치마크 (공유 VM 변동 포함, `ubuntu-latest` 4 vCPU, `Linux-7.0.0-1024-azure-x86_64`, `concurrency=16`, `4` client procs, `0` errors, CI Run `51742486971`)

| 대상 | 배포 크기 | 콜드 스타트 중앙값 | 안정 RSS | S1 401 RPS (p99) | S2 422 RPS (p99) | S3 200 RPS (p99) | S4 201 RPS (p99) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `pump` | `0.87 MiB` | `1.35 ms` | `2.85 MiB` | `32,215.0` (`3.41ms`) | `33,475.7` (`3.41ms`) | `35,167.7` (`3.39ms`) | `34,092.0` (`3.42ms`) |
| `raw_pkg_http` | `0.80 MiB` | `1.25 ms` | `2.77 MiB` | `33,858.7` (`2.48ms`) | `35,046.3` (`3.36ms`) | `31,775.7` (`2.27ms`) | `34,561.3` (`3.17ms`) |
| `express_node` | `2.36 MiB`* | `108.81 ms` | `116.64 MiB` | `10,740.3` (`3.05ms`) | `7,833.0` (`4.21ms`) | `9,145.7` (`3.58ms`) | `8,167.3` (`4.15ms`) |
| `fastapi_uvicorn` | `9.81 MiB`* | `270.14 ms` | `93.21 MiB` | `3,614.7` (`5.59ms`) | `1,402.7` (`14.45ms`) | `1,938.7` (`9.84ms`) | `1,443.3` (`13.48ms`) |

`*` 런타임 본체를 제외한 의존성 디렉터리 크기(`node_modules` / 격리 `site-packages`).

- `pump` vs `raw_pkg_http`: RPS `S1 95.1%`, `S2 95.5%`, `S3 110.7%`(공유 VM 변동), `S4 98.6%` (`>= 85%` 목표 충족). 다만 `p99` 지연 비율은 `S1 1.37x`, `S2 1.01x`, `S3 1.49x`, `S4 1.08x`로 `S1`/`S3`에서 공유 VM 꼬리 지연 목표(`<= 1.2x`)를 초과했다.
- `pump` vs `fastapi_uvicorn`: 콜드 스타트 `200.1x` 빠름, 안정 RSS `32.7x` 낮음, RPS `8.91x`-`23.87x`.
- `pump` vs `express_node`: 콜드 스타트 `80.6x` 빠름, 안정 RSS `40.9x` 낮음, RPS `3.00x`-`4.27x`.

## 검증 명령

```sh
blood check
blood lint
blood test
# VM 전용 `std.Tape` 퍼즈 테스트를 제외한 릴리즈 네이티브 테스트
blood test --release core/src/ctx_tests.blood core/src/problem_tests.blood core/src/middleware_tests.blood core/src/auth_tests.blood core/src/ratelimit_tests.blood core/src/module_tests.blood core/src/openapi_tests.blood core/src/testkit_tests.blood ops/ examples/
blood bench -k bench_dispatch
```

## 라이선스

[MIT](LICENSE) — Copyright (c) 2026 mmmphyun.
