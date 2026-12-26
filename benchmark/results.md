# Benchmark Results

- Date (UTC): 2026-12-26T16:11:01.969771+00:00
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
| **Phase 5d Avg (1 runs, Orig 10)** | **5/10 (50.0%)** | **6/10 (60.0%)** | 1.00 | 43.73s | 0 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| **Phase 5d Avg (1 runs, New 5)** | **2/5 (40.0%)** | **4/5 (80.0%)** | 0.80 | 36.74s | 0 | `{'patch_failed': 1}` |
| **Phase 5d Avg (1 runs, All 15)** | **7/15 (46.7%)** | **10/15 (66.7%)** | 0.93 | 41.40s | 0 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 3}` |
| Phase 5d Run 1 (Orig 10) | 5/10 (50.0%) | 6/10 (60.0%) | 1.00 | 43.73s | 0 | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 2}` |
| Phase 5d Run 1 (New 5) | 2/5 (40.0%) | 4/5 (80.0%) | 0.80 | 36.74s | 0 | `{'patch_failed': 1}` |

## Per-Module Pass Counts Across 1 Runs

| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |
|---|---|---|---:|---:|---:|---:|---|
| original_10 | `01_email_validator` | 1/1 | 1/1 | 0 | 0.00 | 16.66 | `{}` |
| original_10 | `02_task_model` | 1/1 | 1/1 | 0 | 0.00 | 20.06 | `{}` |
| original_10 | `03_slugify_util` | 1/1 | 1/1 | 0 | 0.00 | 17.67 | `{}` |
| original_10 | `04_memory_repo` | 1/1 | 1/1 | 0 | 0.00 | 23.22 | `{}` |
| original_10 | `05_cli_kv_parser` | 1/1 | 1/1 | 0 | 0.00 | 21.34 | `{}` |
| original_10 | `06_json_file_store` | 0/1 | 0/1 | 0 | 3.00 | 69.34 | `{'fixer_no_change': 1}` |
| original_10 | `07_rate_limiter` | 1/1 | 0/1 | 0 | 1.00 | 51.50 | `{}` |
| original_10 | `08_csv_summary` | 0/1 | 0/1 | 0 | 3.00 | 112.58 | `{'bad_code': 1}` |
| original_10 | `09_retry_backoff` | 0/1 | 0/1 | 0 | 2.00 | 48.86 | `{'patch_failed': 1}` |
| original_10 | `10_invoice_calc` | 0/1 | 0/1 | 0 | 1.00 | 56.06 | `{'patch_failed': 1}` |
| new_5 | `11_ini_config_parser` | 1/1 | 0/1 | 0 | 2.00 | 51.05 | `{}` |
| new_5 | `12_semver_compare` | 1/1 | 1/1 | 0 | 0.00 | 31.81 | `{}` |
| new_5 | `13_lru_cache_store` | 0/1 | 0/1 | 0 | 1.00 | 34.45 | `{'patch_failed': 1}` |
| new_5 | `14_matrix_ops` | 1/1 | 1/1 | 0 | 0.00 | 30.95 | `{}` |
| new_5 | `15_event_bus` | 1/1 | 0/1 | 0 | 1.00 | 35.44 | `{}` |

## Run 1 Per-Module Details (`bench-r1-20261226-160040`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 16.66 | none | Module 01_email_validator passed in 1.80s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 20.06 | none | Module 02_task_model passed in 1.83s (retries: 0). |
| original_10 | `03_slugify_util` | PASS | yes | 0 | no | 17.67 | none | Module 03_slugify_util passed in 2.16s (retries: 0). |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 23.22 | none | Module 04_memory_repo passed in 2.30s (retries: 0). |
| original_10 | `05_cli_kv_parser` | PASS | yes | 0 | no | 21.34 | none | Module 05_cli_kv_parser passed in 1.91s (retries: 0). |
| original_10 | `06_json_file_store` | FAIL | no | 3 | no | 69.34 | fixer_no_change | Fixer failed to apply patch to src/bench/json_file_store.py: No-op regeneration: output code is iden |
| original_10 | `07_rate_limiter` | PASS | no | 1 | no | 51.50 | none | Module 07_rate_limiter passed in 2.34s (retries: 1). |
| original_10 | `08_csv_summary` | FAIL | no | 3 | no | 112.58 | bad_code | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): AssertionError: assert |
| original_10 | `09_retry_backoff` | FAIL | no | 2 | no | 48.86 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 1 | no | 56.06 | patch_failed | Fixer failed to apply patch to tests/test_invoice_calc.py: Rejected test edit: test file must contai |
| new_5 | `11_ini_config_parser` | PASS | no | 2 | no | 51.05 | none | Module 11_ini_config_parser passed in 1.78s (retries: 2). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 31.81 | none | Module 12_semver_compare passed in 2.20s (retries: 0). |
| new_5 | `13_lru_cache_store` | FAIL | no | 1 | no | 34.45 | patch_failed | Fixer failed to apply patch to tests/test_lru_cache.py: Rejected test edit: test file must contain a |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 30.95 | none | Module 14_matrix_ops passed in 1.84s (retries: 0). |
| new_5 | `15_event_bus` | PASS | no | 1 | no | 35.44 | none | Module 15_event_bus passed in 2.53s (retries: 1). |
