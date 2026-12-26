# Benchmark Results

- Date (UTC): 2026-12-26T08:08:48.367251+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`, `temperature_retry=0.3`)
- Runs executed: **3**

## Phase 5d Averages Across Runs vs Historical Baselines

| Run / Summary | First-try Pass Rate | Pass Rate After Fixes | Avg Fix Attempts | Avg Time/Module | Test Edits | Failure Categories |
|---|---|---|---:|---:|---:|---|
| Phase 5 Baseline (Orig 10) | 5/10 (50.0%) | 5/10 (50.0%) | 1.50 | 41.41s | 0 | `{'wrong_logic': 5}` |
| Phase 5c Run 1 (Orig 10) | 3/10 (30.0%) | 3/10 (30.0%) | 1.70 | 68.41s | 1 | `{'bad_code': 4, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Phase 5c Run 2 (Orig 10) | 5/10 (50.0%) | 5/10 (50.0%) | 1.20 | 56.17s | 2 | `{'import_error': 2, 'fixer_no_change': 2, 'patch_failed': 1}` |
| Phase 5c Run 1 (New 5) | 3/5 (60.0%) | 3/5 (60.0%) | 1.00 | 54.10s | 1 | `{'patch_failed': 1, 'bad_test': 1}` |
| Phase 5c Run 2 (New 5) | 4/5 (80.0%) | 4/5 (80.0%) | 0.60 | 40.41s | 0 | `{'bad_test': 1}` |
| **Phase 5d Avg (3 runs, Orig 10)** | **14/30 (46.7%)** | **17/30 (56.7%)** | 1.20 | 44.94s | 2 | `{'bad_code': 5, 'patch_failed': 5, 'fixer_no_change': 3}` |
| **Phase 5d Avg (3 runs, New 5)** | **9/15 (60.0%)** | **14/15 (93.3%)** | 0.53 | 32.34s | 2 | `{'patch_failed': 1}` |
| **Phase 5d Avg (3 runs, All 15)** | **23/45 (51.1%)** | **31/45 (68.9%)** | 0.98 | 40.74s | 4 | `{'bad_code': 5, 'patch_failed': 6, 'fixer_no_change': 3}` |
| Phase 5d Run 1 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 1.20 | 50.13s | 1 | `{'bad_code': 2, 'patch_failed': 2}` |
| Phase 5d Run 1 (New 5) | 3/5 (60.0%) | 4/5 (80.0%) | 0.60 | 33.11s | 0 | `{'patch_failed': 1}` |
| Phase 5d Run 2 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 1.10 | 41.71s | 0 | `{'fixer_no_change': 2, 'bad_code': 1, 'patch_failed': 1}` |
| Phase 5d Run 2 (New 5) | 3/5 (60.0%) | 5/5 (100.0%) | 0.40 | 29.92s | 1 | `{}` |
| Phase 5d Run 3 (Orig 10) | 4/10 (40.0%) | 5/10 (50.0%) | 1.30 | 42.98s | 1 | `{'bad_code': 2, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Phase 5d Run 3 (New 5) | 3/5 (60.0%) | 5/5 (100.0%) | 0.60 | 33.99s | 1 | `{}` |

## Per-Module Pass Counts Across 3 Runs

| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |
|---|---|---|---:|---:|---:|---:|---|
| original_10 | `01_email_validator` | 3/3 | 3/3 | 0 | 0.00 | 19.26 | `{}` |
| original_10 | `02_task_model` | 3/3 | 3/3 | 0 | 0.00 | 18.99 | `{}` |
| original_10 | `03_slugify_util` | 3/3 | 3/3 | 0 | 0.00 | 16.44 | `{}` |
| original_10 | `04_memory_repo` | 3/3 | 3/3 | 0 | 0.00 | 23.92 | `{}` |
| original_10 | `05_cli_kv_parser` | 2/3 | 2/3 | 0 | 1.00 | 30.34 | `{'bad_code': 1}` |
| original_10 | `06_json_file_store` | 0/3 | 0/3 | 0 | 2.33 | 68.83 | `{'bad_code': 1, 'fixer_no_change': 2}` |
| original_10 | `07_rate_limiter` | 3/3 | 0/3 | 0 | 2.00 | 68.73 | `{}` |
| original_10 | `08_csv_summary` | 0/3 | 0/3 | 0 | 3.00 | 65.02 | `{'bad_code': 3}` |
| original_10 | `09_retry_backoff` | 0/3 | 0/3 | 0 | 2.00 | 57.43 | `{'patch_failed': 3}` |
| original_10 | `10_invoice_calc` | 0/3 | 0/3 | 2 | 1.67 | 80.44 | `{'patch_failed': 2, 'fixer_no_change': 1}` |
| new_5 | `11_ini_config_parser` | 3/3 | 3/3 | 0 | 0.00 | 25.11 | `{}` |
| new_5 | `12_semver_compare` | 3/3 | 3/3 | 0 | 0.00 | 29.71 | `{}` |
| new_5 | `13_lru_cache_store` | 2/3 | 0/3 | 2 | 1.00 | 34.83 | `{'patch_failed': 1}` |
| new_5 | `14_matrix_ops` | 3/3 | 3/3 | 0 | 0.00 | 29.82 | `{}` |
| new_5 | `15_event_bus` | 3/3 | 0/3 | 0 | 1.67 | 42.25 | `{}` |

## Run 1 Per-Module Details (`bench-r1-20261226-073814`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 31.59 | none | Module 01_email_validator passed in 1.94s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 19.27 | none | Module 02_task_model passed in 1.48s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.52 | none | Module 03_slugify_util passed in 1.56s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 24.12 | none | Module 04_memory_repo passed in 1.55s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 19.81 | none | Module 05_cli_kv_parser passed in 1.45s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 3 | no | 96.44 | bad_code | Module 06_json_file_store failed after 3 fix attempts. Last error (test_failure): failed on setup wi |
| original_10 | `07_rate_limiter` | PASS | no | 2 | no | 79.56 | none | Module 07_rate_limiter passed in 1.73s (retries: 2). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 61.61 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 59.89 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 2 | yes | 92.45 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Test edit limit (1 per module) already re |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 24.94 | none | Module 11_ini_config_parser passed in 1.48s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 29.88 | none | Module 12_semver_compare passed in 1.62s (retries: 0). |
| new_5 | `13_lru_cache_store` | FAIL | no | 1 | no | 34.95 | patch_failed | Fixer failed to apply patch to tests/test_lru_cache.py: Rejected test edit: test file must contain a |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 30.06 | none | Module 14_matrix_ops passed in 1.52s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 2 | no | 45.73 | none | Module 15_event_bus passed in 2.05s (retries: 2). |

## Run 2 Per-Module Details (`bench-r2-20261226-074921`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 13.28 | none | Module 01_email_validator passed in 1.34s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 19.27 | none | Module 02_task_model passed in 2.56s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.61 | none | Module 03_slugify_util passed in 1.61s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 24.80 | none | Module 04_memory_repo passed in 2.14s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 19.95 | none | Module 05_cli_kv_parser passed in 1.58s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 53.78 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 3 | no | 78.24 | none | Module 07_rate_limiter passed in 1.47s (retries: 3). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 75.41 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 56.45 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 1 | no | 59.28 | fixer_no_change | Fixer failed to apply patch to tests/test_invoice_calc.py: No-op regeneration: output code is identi |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 24.75 | none | Module 11_ini_config_parser passed in 1.53s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 29.44 | none | Module 12_semver_compare passed in 1.49s (retries: 0). |
| new_5 | `13_lru_cache_store` | PASS | no | 1 | yes | 35.12 | none | Module 13_lru_cache_store passed in 1.41s (retries: 1). |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 29.22 | none | Module 14_matrix_ops passed in 1.59s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 1 | no | 31.09 | none | Module 15_event_bus passed in 1.41s (retries: 1). |

## Run 3 Per-Module Details (`bench-r3-20261226-075848`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 12.92 | none | Module 01_email_validator passed in 1.41s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 18.42 | none | Module 02_task_model passed in 1.44s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.19 | none | Module 03_slugify_util passed in 1.58s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 22.84 | none | Module 04_memory_repo passed in 1.55s (retries: 0). |
| original_10 | `05_cli_kv_parser` | FAIL | no | 3 | no | 51.25 | bad_code | Module 05_cli_kv_parser failed after 3 fix attempts. Last error (test_failure): Failed: DID NOT RAIS |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 56.28 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 1 | no | 48.38 | none | Module 07_rate_limiter passed in 1.58s (retries: 1). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 58.03 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 55.95 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 2 | yes | 89.59 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Test edit limit (1 per module) already re |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 25.64 | none | Module 11_ini_config_parser passed in 2.06s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 29.80 | none | Module 12_semver_compare passed in 1.67s (retries: 0). |
| new_5 | `13_lru_cache_store` | PASS | no | 1 | yes | 34.41 | none | Module 13_lru_cache_store passed in 1.53s (retries: 1). |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 30.17 | none | Module 14_matrix_ops passed in 1.61s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 2 | no | 49.94 | none | Module 15_event_bus passed in 1.59s (retries: 2). |
