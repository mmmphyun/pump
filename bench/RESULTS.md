# `pump` 정량 벤치마크 결과 (`bench/RESULTS.md`)

- **OS / Arch:** `Linux-7.0.0-1024-azure-x86_64-with-glibc2.43` / `x86_64`
- **CPU Count:** `4`
- **CI Run ID:** `51742486971`
- **Concurrency:** `16` (`4` client procs) | **Warmup:** `1.0s` | **Duration:** `3.0s`

## 배포 크기 / 기동 / 메모리

| 대상 | 배포 크기 (MiB) | 비고 | 콜드 스타트 중앙값 (ms) | 안정 RSS (MiB) |
|---|---:|---|---:|---:|
| pump | 0.87 | single native exe | 1.35 | 2.85 |
| raw_pkg_http | 0.80 | single native exe | 1.25 | 2.77 |
| fastapi_uvicorn | 9.81 | site-packages only (excludes Python runtime) | 270.14 | 93.21 |
| express_node | 2.36 | node_modules only (excludes Node runtime) | 108.81 | 116.64 |

## 처리량 (RPS) 및 지연 (p99 ms)

| 대상 | S1 401 RPS (p99) | S2 422 RPS (p99) | S3 200 RPS (p99) | S4 201 RPS (p99) | 총 에러 |
|---|---:|---:|---:|---:|---:|
| pump | 32215.0 (3.41ms) | 33475.7 (3.41ms) | 35167.7 (3.39ms) | 34092.0 (3.42ms) | 0 |
| raw_pkg_http | 33858.7 (2.48ms) | 35046.3 (3.36ms) | 31775.7 (2.27ms) | 34561.3 (3.17ms) | 0 |
| fastapi_uvicorn | 3614.7 (5.59ms) | 1402.7 (14.45ms) | 1938.7 (9.84ms) | 1443.3 (13.48ms) | 0 |
| express_node | 10740.3 (3.05ms) | 7833.0 (4.21ms) | 9145.7 (3.58ms) | 8167.3 (4.15ms) | 0 |

## `pump` 미들웨어 오버헤드 (`pump` / `raw_pkg_http`)

- `S1_401_reject`: `95.1%` RPS (`32215.0` vs `33858.7`), p99 `1.37x`
- `S2_422_validate`: `95.5%` RPS (`33475.7` vs `35046.3`), p99 `1.01x`
- `S3_200_read`: `110.7%` RPS (`35167.7` vs `31775.7`), p99 `1.49x`
- `S4_201_create`: `98.6%` RPS (`34092.0` vs `34561.3`), p99 `1.08x`

## `pump` vs FastAPI + Uvicorn

- 콜드 스타트: `200.10x` (`1.35ms` vs `270.14ms`)
- 안정 RSS: `32.7x` 낮음 (`2.85` vs `93.21` MiB)
- `S1_401_reject`: `8.91x` RPS (`32215.0` vs `3614.7`)
- `S2_422_validate`: `23.87x` RPS (`33475.7` vs `1402.7`)
- `S3_200_read`: `18.14x` RPS (`35167.7` vs `1938.7`)
- `S4_201_create`: `23.62x` RPS (`34092.0` vs `1443.3`)

## `pump` vs Express / Node.js

- 콜드 스타트: `80.60x` (`1.35ms` vs `108.81ms`)
- 안정 RSS: `40.9x` 낮음 (`2.85` vs `116.64` MiB)
- `S1_401_reject`: `3.00x` RPS (`32215.0` vs `10740.3`)
- `S2_422_validate`: `4.27x` RPS (`33475.7` vs `7833.0`)
- `S3_200_read`: `3.85x` RPS (`35167.7` vs `9145.7`)
- `S4_201_create`: `4.17x` RPS (`34092.0` vs `8167.3`)
