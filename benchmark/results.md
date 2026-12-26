# Benchmark Results

- Date (UTC): 2026-12-26T15:25:08.184714+00:00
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
| **Phase 5d Avg (1 runs, Orig 10)** | **5/10 (50.0%)** | **6/10 (60.0%)** | 1.00 | 53.71s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| **Phase 5d Avg (1 runs, New 5)** | **2/5 (40.0%)** | **4/5 (80.0%)** | 0.60 | 41.66s | 0 | `{'patch_failed': 1}` |
| **Phase 5d Avg (1 runs, All 15)** | **7/15 (46.7%)** | **10/15 (66.7%)** | 0.87 | 49.69s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 3}` |
| Phase 5d Run 1 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 1.00 | 53.71s | 1 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| Phase 5d Run 1 (New 5) | 2/5 (40.0%) | 4/5 (80.0%) | 0.60 | 41.66s | 0 | `{'patch_failed': 1}` |

## Per-Module Pass Counts Across 1 Runs

| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |
|---|---|---|---:|---:|---:|---:|---|
| original_10 | `01_email_validator` | 1/1 | 1/1 | 0 | 0.00 | 26.47 | `{}` |
| original_10 | `02_task_model` | 1/1 | 1/1 | 0 | 0.00 | 26.53 | `{}` |
| original_10 | `03_slugify_util` | 1/1 | 1/1 | 0 | 0.00 | 23.89 | `{}` |
| original_10 | `04_memory_repo` | 1/1 | 1/1 | 0 | 0.00 | 32.49 | `{}` |
| original_10 | `05_cli_kv_parser` | 1/1 | 1/1 | 0 | 0.00 | 27.12 | `{}` |
| original_10 | `06_json_file_store` | 0/1 | 0/1 | 0 | 2.00 | 73.06 | `{'fixer_no_change': 1}` |
| original_10 | `07_rate_limiter` | 1/1 | 0/1 | 0 | 1.00 | 60.30 | `{}` |
| original_10 | `08_csv_summary` | 0/1 | 0/1 | 0 | 3.00 | 106.28 | `{'bad_code': 1}` |
| original_10 | `09_retry_backoff` | 0/1 | 0/1 | 0 | 2.00 | 60.33 | `{'patch_failed': 1}` |
| original_10 | `10_invoice_calc` | 0/1 | 0/1 | 1 | 2.00 | 100.66 | `{'patch_failed': 1}` |
| new_5 | `11_ini_config_parser` | 1/1 | 0/1 | 0 | 1.00 | 50.05 | `{}` |
| new_5 | `12_semver_compare` | 1/1 | 1/1 | 0 | 0.00 | 37.41 | `{}` |
| new_5 | `13_lru_cache_store` | 0/1 | 0/1 | 0 | 1.00 | 36.20 | `{'patch_failed': 1}` |
| new_5 | `14_matrix_ops` | 1/1 | 1/1 | 0 | 0.00 | 35.62 | `{}` |
| new_5 | `15_event_bus` | 1/1 | 0/1 | 0 | 1.00 | 49.00 | `{}` |

## Run 1 Per-Module Details (`bench-r1-20261226-151242`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 26.47 | none | Module 01_email_validator passed in 5.51s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 26.53 | none | Module 02_task_model passed in 5.97s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 23.89 | none | Module 03_slugify_util passed in 5.86s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 32.49 | none | Module 04_memory_repo passed in 5.58s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 27.12 | none | Module 05_cli_kv_parser passed in 2.38s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 2 | no | 73.06 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 1 | no | 60.30 | none | Module 07_rate_limiter passed in 6.44s (retries: 1). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 106.28 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): NameError: name 'io' i |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 60.33 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 2 | yes | 100.66 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Test edit limit (1 per module) already re |
| new_5 | `11_ini_config_parser` | PASS | no | 1 | no | 50.05 | none | Module 11_ini_config_parser passed in 5.22s (retries: 1). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 37.41 | none | Module 12_semver_compare passed in 6.12s (retries: 0). |
| new_5 | `13_lru_cache_store` | FAIL | no | 1 | no | 36.20 | patch_failed | Fixer failed to apply patch to tests/test_lru_cache.py: Expected exactly 1 fenced code block, found  |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 35.62 | none | Module 14_matrix_ops passed in 5.97s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 1 | no | 49.00 | none | Module 15_event_bus passed in 5.20s (retries: 1). |
