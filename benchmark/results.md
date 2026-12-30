# Benchmark Results

- Date (UTC): 2026-12-30T14:40:05.394031+00:00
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
| **Phase 5d Avg (1 runs, Orig 10)** | **5/10 (50.0%)** | **6/10 (60.0%)** | 1.10 | 42.84s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| **Phase 5d Avg (1 runs, New 5)** | **3/5 (60.0%)** | **4/5 (80.0%)** | 0.60 | 31.87s | 0 | `{'patch_failed': 1}` |
| **Phase 5d Avg (1 runs, All 15)** | **8/15 (53.3%)** | **10/15 (66.7%)** | 0.93 | 39.18s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 3}` |
| Phase 5d Run 1 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 1.10 | 42.84s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| Phase 5d Run 1 (New 5) | 3/5 (60.0%) | 4/5 (80.0%) | 0.60 | 31.87s | 0 | `{'patch_failed': 1}` |

## Per-Module Pass Counts Across 1 Runs

| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |
|---|---|---|---:|---:|---:|---:|---|
| original_10 | `01_email_validator` | 1/1 | 1/1 | 0 | 0.00 | 15.64 | `{}` |
| original_10 | `02_task_model` | 1/1 | 1/1 | 0 | 0.00 | 18.67 | `{}` |
| original_10 | `03_slugify_util` | 1/1 | 1/1 | 0 | 0.00 | 16.02 | `{}` |
| original_10 | `04_memory_repo` | 1/1 | 1/1 | 0 | 0.00 | 23.81 | `{}` |
| original_10 | `05_cli_kv_parser` | 1/1 | 1/1 | 0 | 0.00 | 19.48 | `{}` |
| original_10 | `06_json_file_store` | 0/1 | 0/1 | 0 | 2.00 | 53.97 | `{'fixer_no_change': 1}` |
| original_10 | `07_rate_limiter` | 1/1 | 0/1 | 0 | 2.00 | 68.27 | `{}` |
| original_10 | `08_csv_summary` | 0/1 | 0/1 | 0 | 3.00 | 76.36 | `{'bad_code': 1}` |
| original_10 | `09_retry_backoff` | 0/1 | 0/1 | 0 | 2.00 | 57.52 | `{'patch_failed': 1}` |
| original_10 | `10_invoice_calc` | 0/1 | 0/1 | 1 | 2.00 | 78.69 | `{'patch_failed': 1}` |
| new_5 | `11_ini_config_parser` | 1/1 | 1/1 | 0 | 0.00 | 24.52 | `{}` |
| new_5 | `12_semver_compare` | 1/1 | 1/1 | 0 | 0.00 | 26.84 | `{}` |
| new_5 | `13_lru_cache_store` | 0/1 | 0/1 | 0 | 1.00 | 35.75 | `{'patch_failed': 1}` |
| new_5 | `14_matrix_ops` | 1/1 | 1/1 | 0 | 0.00 | 29.53 | `{}` |
| new_5 | `15_event_bus` | 1/1 | 0/1 | 0 | 2.00 | 42.69 | `{}` |

## Run 1 Per-Module Details (`bench-r1-20261230-143017`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 15.64 | none | Module 01_email_validator passed in 1.38s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 18.67 | none | Module 02_task_model passed in 1.31s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.02 | none | Module 03_slugify_util passed in 1.34s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 23.81 | none | Module 04_memory_repo passed in 1.42s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 19.48 | none | Module 05_cli_kv_parser passed in 1.38s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 53.97 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 2 | no | 68.27 | none | Module 07_rate_limiter passed in 1.31s (retries: 2). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 76.36 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 57.52 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 2 | yes | 78.69 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Test edit limit (1 per module) already re |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 24.52 | none | Module 11_ini_config_parser passed in 1.38s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 26.84 | none | Module 12_semver_compare passed in 1.50s (retries: 0). |
| new_5 | `13_lru_cache_store` | FAIL | no | 1 | no | 35.75 | patch_failed | Fixer failed to apply patch to tests/test_lru_cache.py: Edited test file has syntax error at line 3: |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 29.53 | none | Module 14_matrix_ops passed in 1.41s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 2 | no | 42.69 | none | Module 15_event_bus passed in 1.36s (retries: 2). |
