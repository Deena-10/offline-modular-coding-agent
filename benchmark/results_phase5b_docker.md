# Phase 8 Benchmark Results

- Date (UTC): 2026-12-21T13:48:54.992300+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`)

## 3-Module Cross-Module Chain (1 runs)

| Module | Pass Count | Blocked Count | Run Outcomes |
|---|---:|---:|---|
| `01_catalog_item` | 1/1 | 0 | r1:passing(r=0) |
| `02_shopping_cart` | 1/1 | 0 | r1:passing(r=1) |
| `03_order_checkout` | 1/1 | 0 | r1:passing(r=1) |

- Full-chain passes (3/3 modules passed): **1/1**
- Total chain module passes: **3/3**
- Sandbox mode: `docker` | Avg chain elapsed: **150.66s** | Avg per module: **50.22s**
