# Phase 8 Benchmark Results

- Date (UTC): 2026-12-21T13:27:04.348912+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`)

## 3-Module Cross-Module Chain (3 runs)

| Module | Pass Count | Blocked Count | Run Outcomes |
|---|---:|---:|---|
| `01_catalog_item` | 3/3 | 0 | r1:passing(r=0), r2:passing(r=0), r3:passing(r=0) |
| `02_shopping_cart` | 3/3 | 0 | r1:passing(r=1), r2:passing(r=1), r3:passing(r=1) |
| `03_order_checkout` | 2/3 | 0 | r1:passing(r=1), r2:failed(r=1), r3:passing(r=0) |

- Full-chain passes (3/3 modules passed): **2/3**
- Total chain module passes: **8/9**

## 15-Spec Regression Check vs Phase 5d Baseline

- Original 10: **6/10** (first-try 4/10, avg retries 1.10, avg time 40.52s) vs Phase 5d avg 18/30 (60.0%)
- New 5: **3/5** (first-try 1/5, avg retries 1.60, avg time 45.45s) vs Phase 5d avg 12/15 (80.0%)
- All 15: **9/15** (first-try 5/15, avg retries 1.27, avg time 42.16s) vs Phase 5d avg 30/45 (66.7%)

| Suite | Module | Phase 8 Result | Retries | Time (s) | Category | Phase 5d Count | Delta vs Phase 5d |
|---|---|---|---:|---:|---|---|---|
| original_10 | `01_email_validator` | PASS | 0 | 13.08 | none | 3/3 | SAME/OK |
| original_10 | `02_task_model` | PASS | 0 | 18.41 | none | 3/3 | SAME/OK |
| original_10 | `03_slugify_util` | PASS | 2 | 33.52 | none | 3/3 | SAME/OK |
| original_10 | `04_memory_repo` | PASS | 0 | 24.70 | none | 3/3 | SAME/OK |
| original_10 | `05_cli_kv_parser` | PASS | 0 | 19.80 | none | 2/3 | SAME/OK |
| original_10 | `06_json_file_store` | FAIL | 3 | 63.53 | fixer_no_change | 0/3 | SAME/OK |
| original_10 | `07_rate_limiter` | PASS | 1 | 53.77 | none | 3/3 | SAME/OK |
| original_10 | `08_csv_summary` | FAIL | 3 | 81.00 | bad_code | 0/3 | SAME/OK |
| original_10 | `09_retry_backoff` | FAIL | 1 | 41.31 | patch_failed | 0/3 | SAME/OK |
| original_10 | `10_invoice_calc` | FAIL | 1 | 56.03 | patch_failed | 1/3 | SAME/OK |
| new_5 | `11_ini_config_parser` | FAIL | 3 | 55.30 | bad_code | 3/3 | WORSE (was 3/3) |
| new_5 | `12_semver_compare` | FAIL | 3 | 67.38 | bad_code | 2/3 | WORSE (was 2/3) |
| new_5 | `13_lru_cache_store` | PASS | 1 | 41.64 | none | 2/3 | SAME/OK |
| new_5 | `14_matrix_ops` | PASS | 0 | 29.47 | none | 2/3 | SAME/OK |
| new_5 | `15_event_bus` | PASS | 1 | 33.45 | none | 3/3 | SAME/OK |

- Modules that got worse vs Phase 5d: 11_ini_config_parser (PASS 3/3 in Phase 5d -> FAIL now: bad_code), 12_semver_compare (2/3 in Phase 5d -> FAIL now: bad_code)
