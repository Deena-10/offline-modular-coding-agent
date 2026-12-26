# Benchmark Results

- Date (UTC): 2026-12-26T14:27:16.501271+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`, `temperature_retry=0.3`)
- Runs executed: **1**

## Phase 5d Averages Across Runs vs Historical Baselines

| Run / Summary | First-try Pass Rate | Pass Rate After Fixes | Avg Fix Attempts | Avg Time/Module | Test Edits | Failure Categories |
|---|---|---|---:|---:|---:|---|
| Phase 5 Baseline (Orig 10) | 5/10 (50.0%) | 5/10 (50.0%) | 1.50 | 41.41s | 0 | `{'wrong_logic': 5}` |
| Phase 5c Run 1 (Orig 10) | 3/10 (30.0%) | 3/10 (30.0%) | 1.70 | 68.41s | 1 | `{'bad_code': 4, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Phase 5c Run 2 (Orig 10) | 5/10 (50.0%) | 5/10 (50.0%) | 1.20 | 56.17s | 2 | `{'import_error': 2, 'fixer_no_change': 2, 'patch_failed': 1}` |
| Phase 5c Run 1 (New 5) | 3/5 (60.0%) | 3/5 (60.0%) | 1.00 | 54.10s | 1 | `{'patch_failed': 1, 'bad_test': 1}` |
| Phase 5c Run 2 (New 5) | 4/5 (80.0%) | 4/5 (80.0%) | 0.60 | 40.41s | 0 | `{'bad_test': 1}` |
| **Phase 5d Avg (1 runs, Orig 10)** | **5/10 (50.0%)** | **6/10 (60.0%)** | 1.10 | 53.31s | 0 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| **Phase 5d Avg (1 runs, New 5)** | **2/5 (40.0%)** | **5/5 (100.0%)** | 0.80 | 48.77s | 1 | `{}` |
| **Phase 5d Avg (1 runs, All 15)** | **7/15 (46.7%)** | **11/15 (73.3%)** | 1.00 | 51.80s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| Phase 5d Run 1 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 1.10 | 53.31s | 0 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| Phase 5d Run 1 (New 5) | 2/5 (40.0%) | 5/5 (100.0%) | 0.80 | 48.77s | 1 | `{}` |

## Per-Module Pass Counts Across 1 Runs

| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |
|---|---|---|---:|---:|---:|---:|---|
| original_10 | `01_email_validator` | 1/1 | 1/1 | 0 | 0.00 | 22.41 | `{}` |
| original_10 | `02_task_model` | 1/1 | 1/1 | 0 | 0.00 | 19.78 | `{}` |
| original_10 | `03_slugify_util` | 1/1 | 1/1 | 0 | 0.00 | 17.98 | `{}` |
| original_10 | `04_memory_repo` | 1/1 | 1/1 | 0 | 0.00 | 26.50 | `{}` |
| original_10 | `05_cli_kv_parser` | 1/1 | 1/1 | 0 | 0.00 | 21.86 | `{}` |
| original_10 | `06_json_file_store` | 0/1 | 0/1 | 0 | 2.00 | 61.36 | `{'fixer_no_change': 1}` |
| original_10 | `07_rate_limiter` | 1/1 | 0/1 | 0 | 3.00 | 104.83 | `{}` |
| original_10 | `08_csv_summary` | 0/1 | 0/1 | 0 | 3.00 | 125.67 | `{'bad_code': 1}` |
| original_10 | `09_retry_backoff` | 0/1 | 0/1 | 0 | 2.00 | 65.70 | `{'patch_failed': 1}` |
| original_10 | `10_invoice_calc` | 0/1 | 0/1 | 0 | 1.00 | 67.05 | `{'patch_failed': 1}` |
| new_5 | `11_ini_config_parser` | 1/1 | 0/1 | 0 | 1.00 | 53.86 | `{}` |
| new_5 | `12_semver_compare` | 1/1 | 1/1 | 0 | 0.00 | 39.48 | `{}` |
| new_5 | `13_lru_cache_store` | 1/1 | 0/1 | 1 | 1.00 | 45.81 | `{}` |
| new_5 | `14_matrix_ops` | 1/1 | 1/1 | 0 | 0.00 | 38.84 | `{}` |
| new_5 | `15_event_bus` | 1/1 | 0/1 | 0 | 2.00 | 65.88 | `{}` |

## Run 1 Per-Module Details (`bench-r1-20261226-141419`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 22.41 | none | Module 01_email_validator passed in 2.00s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 19.78 | none | Module 02_task_model passed in 1.98s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 17.98 | none | Module 03_slugify_util passed in 1.94s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 26.50 | none | Module 04_memory_repo passed in 2.12s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 21.86 | none | Module 05_cli_kv_parser passed in 1.98s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 61.36 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 3 | no | 104.83 | none | Module 07_rate_limiter passed in 1.92s (retries: 3). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 125.67 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 65.70 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 1 | no | 67.05 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Edited test file has syntax error at line |
| new_5 | `11_ini_config_parser` | PASS | no | 1 | no | 53.86 | none | Module 11_ini_config_parser passed in 5.30s (retries: 1). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 39.48 | none | Module 12_semver_compare passed in 5.94s (retries: 0). |
| new_5 | `13_lru_cache_store` | PASS | no | 1 | yes | 45.81 | none | Module 13_lru_cache_store passed in 5.91s (retries: 1). |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 38.84 | none | Module 14_matrix_ops passed in 5.69s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 2 | no | 65.88 | none | Module 15_event_bus passed in 5.59s (retries: 2). |
