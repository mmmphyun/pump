# `pump` 정량 벤치마크 결과 (`bench/RESULTS.md`)

- **OS / Arch:** `Linux-7.0.0-1024-azure-x86_64-with-glibc2.43` / `x86_64`
- **CPU Count:** `4`
- **CI Run ID:** `51748886539`
- **Concurrency:** `16` (`4` client procs) | **Warmup:** `1.0s` | **Duration:** `3.0s`

## 배포 크기 / 기동 / 메모리

| 대상 | 배포 크기 (MiB) | 비고 | 콜드 스타트 중앙값 (ms) | 안정 RSS (MiB) |
|---|---:|---|---:|---:|
| pump | 0.87 | single native exe | 1.24 | 2.84 |
| raw_pkg_http | 0.80 | single native exe | 1.23 | 2.78 |
| fastapi_uvicorn | 9.81 | site-packages only (excludes Python runtime) | 258.61 | 95.62 |
| express_node | 2.36 | node_modules only (excludes Node runtime) | 102.42 | 112.82 |

## 처리량 (RPS) 및 지연 (p99 ms)

| 대상 | S1 401 RPS (p99) | S2 422 RPS (p99) | S3 200 RPS (p99) | S4 201 RPS (p99) | 총 에러 |
|---|---:|---:|---:|---:|---:|
| pump | 33983.3 (3.39ms) | 33680.3 (3.40ms) | 34244.0 (3.41ms) | 32678.7 (3.39ms) | 0 |
| raw_pkg_http | 34430.0 (2.33ms) | 33885.3 (2.71ms) | 33690.3 (2.01ms) | 29860.0 (1.88ms) | 0 |
| fastapi_uvicorn | 3568.7 (5.99ms) | 1412.0 (12.80ms) | 2129.3 (8.73ms) | 1578.7 (11.40ms) | 0 |
| express_node | 11114.7 (3.06ms) | 7940.7 (4.11ms) | 9337.3 (3.48ms) | 7937.0 (4.05ms) | 0 |

## `pump` 미들웨어 오버헤드 (`pump` / `raw_pkg_http`)

- `S1_401_reject`: `98.7%` RPS (`33983.3` vs `34430.0`), p99 `1.46x`
- `S2_422_validate`: `99.4%` RPS (`33680.3` vs `33885.3`), p99 `1.25x`
- `S3_200_read`: `101.6%` RPS (`34244.0` vs `33690.3`), p99 `1.70x`
- `S4_201_create`: `109.4%` RPS (`32678.7` vs `29860.0`), p99 `1.80x`

## `pump` vs FastAPI + Uvicorn

- 콜드 스타트: `208.56x` (`1.24ms` vs `258.61ms`)
- 안정 RSS: `33.7x` 낮음 (`2.84` vs `95.62` MiB)
- `S1_401_reject`: `9.52x` RPS (`33983.3` vs `3568.7`)
- `S2_422_validate`: `23.85x` RPS (`33680.3` vs `1412.0`)
- `S3_200_read`: `16.08x` RPS (`34244.0` vs `2129.3`)
- `S4_201_create`: `20.70x` RPS (`32678.7` vs `1578.7`)

## `pump` vs Express / Node.js

- 콜드 스타트: `82.60x` (`1.24ms` vs `102.42ms`)
- 안정 RSS: `39.7x` 낮음 (`2.84` vs `112.82` MiB)
- `S1_401_reject`: `3.06x` RPS (`33983.3` vs `11114.7`)
- `S2_422_validate`: `4.24x` RPS (`33680.3` vs `7940.7`)
- `S3_200_read`: `3.67x` RPS (`34244.0` vs `9337.3`)
- `S4_201_create`: `4.12x` RPS (`32678.7` vs `7937.0`)
