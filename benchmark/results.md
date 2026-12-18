# Benchmark Results

- Date (UTC): 2026-12-18T13:50:33.803228+00:00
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
| **Phase 5d Avg (3 runs, Orig 10)** | **14/30 (46.7%)** | **18/30 (60.0%)** | 1.10 | 44.64s | 1 | `{'fixer_no_change': 2, 'bad_code': 5, 'patch_failed': 5}` |
| **Phase 5d Avg (3 runs, New 5)** | **7/15 (46.7%)** | **12/15 (80.0%)** | 0.93 | 35.14s | 2 | `{'patch_failed': 1, 'bad_code': 2}` |
| **Phase 5d Avg (3 runs, All 15)** | **21/45 (46.7%)** | **30/45 (66.7%)** | 1.04 | 41.47s | 3 | `{'fixer_no_change': 2, 'bad_code': 7, 'patch_failed': 6}` |
| Phase 5d Run 1 (Orig 10) | 5/10 (50.0%) | 7/10 (70.0%) | 1.20 | 57.30s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 1}` |
| Phase 5d Run 1 (New 5) | 2/5 (40.0%) | 3/5 (60.0%) | 1.20 | 37.25s | 0 | `{'patch_failed': 1, 'bad_code': 1}` |
| Phase 5d Run 2 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 0.90 | 35.52s | 0 | `{'bad_code': 2, 'patch_failed': 2}` |
| Phase 5d Run 2 (New 5) | 3/5 (60.0%) | 5/5 (100.0%) | 0.40 | 28.11s | 1 | `{}` |
| Phase 5d Run 3 (Orig 10) | 4/10 (40.0%) | 5/10 (50.0%) | 1.20 | 41.10s | 0 | `{'bad_code': 2, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Phase 5d Run 3 (New 5) | 2/5 (40.0%) | 4/5 (80.0%) | 1.20 | 40.06s | 1 | `{'bad_code': 1}` |

## Per-Module Pass Counts Across 3 Runs

| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |
|---|---|---|---:|---:|---:|---:|---|
| original_10 | `01_email_validator` | 3/3 | 3/3 | 0 | 0.00 | 17.68 | `{}` |
| original_10 | `02_task_model` | 3/3 | 3/3 | 0 | 0.00 | 18.38 | `{}` |
| original_10 | `03_slugify_util` | 3/3 | 3/3 | 0 | 0.00 | 16.32 | `{}` |
| original_10 | `04_memory_repo` | 3/3 | 3/3 | 0 | 0.00 | 23.34 | `{}` |
| original_10 | `05_cli_kv_parser` | 2/3 | 2/3 | 0 | 1.00 | 30.37 | `{'bad_code': 1}` |
| original_10 | `06_json_file_store` | 0/3 | 0/3 | 0 | 2.33 | 53.85 | `{'fixer_no_change': 2, 'bad_code': 1}` |
| original_10 | `07_rate_limiter` | 3/3 | 0/3 | 0 | 2.00 | 66.75 | `{}` |
| original_10 | `08_csv_summary` | 0/3 | 0/3 | 0 | 3.00 | 76.11 | `{'bad_code': 3}` |
| original_10 | `09_retry_backoff` | 0/3 | 0/3 | 0 | 1.00 | 42.81 | `{'patch_failed': 3}` |
| original_10 | `10_invoice_calc` | 1/3 | 0/3 | 1 | 1.67 | 100.79 | `{'patch_failed': 2}` |
| new_5 | `11_ini_config_parser` | 3/3 | 3/3 | 0 | 0.00 | 25.07 | `{}` |
| new_5 | `12_semver_compare` | 2/3 | 2/3 | 0 | 1.00 | 41.69 | `{'bad_code': 1}` |
| new_5 | `13_lru_cache_store` | 2/3 | 0/3 | 2 | 1.00 | 31.41 | `{'patch_failed': 1}` |
| new_5 | `14_matrix_ops` | 2/3 | 2/3 | 0 | 1.00 | 39.23 | `{'bad_code': 1}` |
| new_5 | `15_event_bus` | 3/3 | 0/3 | 0 | 1.67 | 38.31 | `{}` |

## Run 1 Per-Module Details (`bench-r1-20261218-131927`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 26.81 | none | Module 01_email_validator passed in 1.48s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 18.50 | none | Module 02_task_model passed in 1.36s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.69 | none | Module 03_slugify_util passed in 1.34s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 24.42 | none | Module 04_memory_repo passed in 1.48s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 20.20 | none | Module 05_cli_kv_parser passed in 1.41s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 56.06 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 3 | no | 89.76 | none | Module 07_rate_limiter passed in 1.30s (retries: 3). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 81.94 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): AssertionError: assert |
| original_10 | `09_retry_backoff` | FAIL | no | 1 | no | 45.84 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | PASS | no | 3 | yes | 192.75 | none | Module 10_invoice_calc passed in 1.41s (retries: 3). |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 25.50 | none | Module 11_ini_config_parser passed in 1.59s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 27.23 | none | Module 12_semver_compare passed in 1.34s (retries: 0). |
| new_5 | `13_lru_cache_store` | FAIL | no | 1 | no | 33.69 | patch_failed | Fixer failed to apply patch to tests/test_lru_cache.py: Rejected test edit: test file must contain a |
| new_5 | `14_matrix_ops` | FAIL | no | 3 | no | 58.16 | bad_code | Module 14_matrix_ops failed after 3 fix attempts. Last error (test_failure): IndexError: list index  |
| new_5 | `15_event_bus` | PASS | no | 2 | no | 41.67 | none | Module 15_event_bus passed in 1.34s (retries: 2). |

## Run 2 Per-Module Details (`bench-r2-20261218-133206`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 13.45 | none | Module 01_email_validator passed in 1.59s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 18.41 | none | Module 02_task_model passed in 1.51s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.12 | none | Module 03_slugify_util passed in 1.26s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 22.17 | none | Module 04_memory_repo passed in 1.28s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 19.61 | none | Module 05_cli_kv_parser passed in 1.34s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 3 | no | 51.00 | bad_code | Module 06_json_file_store failed after 3 fix attempts. Last error (test_failure): failed on setup wi |
| original_10 | `07_rate_limiter` | PASS | no | 1 | no | 47.74 | none | Module 07_rate_limiter passed in 1.33s (retries: 1). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 74.17 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): AssertionError: assert |
| original_10 | `09_retry_backoff` | FAIL | no | 1 | no | 39.08 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 1 | no | 53.45 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Rejected test edit: test file must contai |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 25.28 | none | Module 11_ini_config_parser passed in 1.73s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 30.12 | none | Module 12_semver_compare passed in 1.66s (retries: 0). |
| new_5 | `13_lru_cache_store` | PASS | no | 1 | yes | 23.24 | none | Module 13_lru_cache_store passed in 1.33s (retries: 1). |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 30.22 | none | Module 14_matrix_ops passed in 1.59s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 1 | no | 31.70 | none | Module 15_event_bus passed in 1.25s (retries: 1). |

## Run 3 Per-Module Details (`bench-r3-20261218-134022`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 12.78 | none | Module 01_email_validator passed in 1.45s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 18.23 | none | Module 02_task_model passed in 1.34s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 16.16 | none | Module 03_slugify_util passed in 1.31s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 23.44 | none | Module 04_memory_repo passed in 1.36s (retries: 0). |
| original_10 | `05_cli_kv_parser` | FAIL | no | 3 | no | 51.30 | bad_code | Module 05_cli_kv_parser failed after 3 fix attempts. Last error (test_failure): Failed: DID NOT RAIS |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 54.50 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 2 | no | 62.75 | none | Module 07_rate_limiter passed in 1.56s (retries: 2). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 72.22 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 1 | no | 43.50 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 1 | no | 56.16 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Rejected test edit: test file must contai |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 24.42 | none | Module 11_ini_config_parser passed in 1.33s (retries: 0). |
| new_5 | `12_semver_compare` | FAIL | no | 3 | no | 67.72 | bad_code | Module 12_semver_compare failed after 3 fix attempts. Last error (test_failure): Failed: DID NOT RAI |
| new_5 | `13_lru_cache_store` | PASS | no | 1 | yes | 37.30 | none | Module 13_lru_cache_store passed in 1.38s (retries: 1). |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 29.31 | none | Module 14_matrix_ops passed in 1.38s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 2 | no | 41.56 | none | Module 15_event_bus passed in 1.36s (retries: 2). |
