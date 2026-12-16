# Benchmark Results

- Date (UTC): 2026-12-16T14:51:57.708750+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`)

## Comparison vs Phase 5 Baseline (Original 10 Specs)

| Run | First-try Pass Rate | Pass Rate After Fixes | Avg Fix Attempts | Avg Time/Module | Test Edits | Failure Categories |
|---|---|---|---:|---:|---:|---|
| Phase 5 Baseline | 5/10 (50.0%) | 5/10 (50.0%) | 1.50 | 41.41s | 0 | `{'wrong_logic': 5}` |
| Phase 5c Run 1 (Orig 10) | 3/10 (30.0%) | 3/10 (30.0%) | 1.70 | 68.41s | 1 | `{'bad_code': 4, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Phase 5c Run 1 (New 5 held-out) | 3/5 (60.0%) | 3/5 (60.0%) | 1.00 | 54.10s | 1 | `{'patch_failed': 1, 'bad_test': 1}` |
| Phase 5c Run 2 (Orig 10) | 5/10 (50.0%) | 5/10 (50.0%) | 1.20 | 56.17s | 2 | `{'import_error': 2, 'fixer_no_change': 2, 'patch_failed': 1}` |
| Phase 5c Run 2 (New 5 held-out) | 4/5 (80.0%) | 4/5 (80.0%) | 0.60 | 40.41s | 0 | `{'bad_test': 1}` |

## Run 1 Per-Module Details (`bench-r1-20261216-142319`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 16.52 | none | Module 01_email_validator passed in 1.62s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 17.38 | none | Module 02_task_model passed in 1.53s (retries: 0). |
| original_10 | `03_slugify_util` | FAIL | no | 3 | no | 67.19 | bad_code | Module 03_slugify_util failed after 3 fix attempts. Last error (test_failure): AssertionError: asser |
| original_10 | `04_memory_repo` | FAIL | no | 3 | no | 166.45 | fixer_no_change | Fixer failed to apply patch to src/bench/memory_repo.py: No-op regeneration: output code is identica |
| original_10 | `05_cli_kv_parser` | FAIL | no | 3 | no | 61.58 | bad_code | Module 05_cli_kv_parser failed after 3 fix attempts. Last error (test_failure): Failed: DID NOT RAIS |
| original_10 | `06_json_file_store` | FAIL | no | 1 | no | 33.33 | patch_failed | Fixer failed to apply patch to tests/test_json_file_store.py: Rejected test edit: cannot delete exis |
| original_10 | `07_rate_limiter` | FAIL | no | 3 | no | 126.92 | bad_code | Module 07_rate_limiter failed after 3 fix attempts. Last error (test_failure): AssertionError: asser |
| original_10 | `08_csv_summary` | PASS | yes | 0 | no | 28.00 | none | Module 08_csv_summary passed in 1.48s (retries: 0). |
| original_10 | `09_retry_backoff` | FAIL | no | 1 | no | 47.38 | patch_failed | Fixer failed to apply patch to tests/test_retry_backoff.py: Edited test file has syntax error at lin |
| original_10 | `10_invoice_calc` | FAIL | no | 3 | yes | 119.38 | bad_code | Module 10_invoice_calc failed after 3 fix attempts. Last error (test_failure): NameError: name 'src' |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 31.80 | none | Module 11_ini_config_parser passed in 1.47s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 36.97 | none | Module 12_semver_compare passed in 1.50s (retries: 0). |
| new_5 | `13_lru_cache_store` | FAIL | no | 2 | yes | 97.36 | patch_failed | Fixer failed to apply patch to tests/test_lru_cache.py: Test edit limit (1 per module) already reach |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 32.27 | none | Module 14_matrix_ops passed in 1.69s (retries: 0). |
| new_5 | `15_event_bus` | FAIL | no | 3 | no | 72.11 | bad_test | Module 15_event_bus failed after 3 fix attempts. Last error (test_failure): AttributeError: 'EventBu |

## Run 2 Per-Module Details (`bench-r2-20261216-143913`)

| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |
|---|---|---|---|---:|---|---:|---|---|
| original_10 | `01_email_validator` | PASS | yes | 0 | no | 12.77 | none | Module 01_email_validator passed in 1.42s (retries: 0). |
| original_10 | `02_task_model` | PASS | yes | 0 | no | 16.09 | none | Module 02_task_model passed in 1.33s (retries: 0). |
| original_10 | `03_slugify_util` | FAIL | no | 3 | no | 65.55 | import_error | Module 03_slugify_util failed after 3 fix attempts. Last error (syntax): SyntaxError: from __future_ |
| original_10 | `04_memory_repo` | PASS | yes | 0 | no | 23.78 | none | Module 04_memory_repo passed in 1.39s (retries: 0). |
| original_10 | `05_cli_kv_parser` | FAIL | no | 2 | no | 108.88 | fixer_no_change | Fixer failed to apply patch to src/bench/cli_kv_parser.py: No-op regeneration: output code is identi |
| original_10 | `06_json_file_store` | PASS | yes | 0 | no | 25.80 | none | Module 06_json_file_store passed in 1.58s (retries: 0). |
| original_10 | `07_rate_limiter` | FAIL | no | 3 | yes | 100.73 | fixer_no_change | Fixer failed to apply patch to src/bench/rate_limiter.py: No-op regeneration: output code is identic |
| original_10 | `08_csv_summary` | FAIL | no | 1 | no | 47.52 | patch_failed | Fixer failed to apply patch to tests/test_csv_summary.py: Rejected test edit: cannot delete existing |
| original_10 | `09_retry_backoff` | PASS | yes | 0 | no | 23.33 | none | Module 09_retry_backoff passed in 1.62s (retries: 0). |
| original_10 | `10_invoice_calc` | FAIL | no | 3 | yes | 137.22 | import_error | Module 10_invoice_calc failed after 3 fix attempts. Last error (syntax): SyntaxError: from __future_ |
| new_5 | `11_ini_config_parser` | PASS | yes | 0 | no | 30.83 | none | Module 11_ini_config_parser passed in 1.42s (retries: 0). |
| new_5 | `12_semver_compare` | PASS | yes | 0 | no | 34.89 | none | Module 12_semver_compare passed in 1.41s (retries: 0). |
| new_5 | `13_lru_cache_store` | PASS | yes | 0 | no | 30.22 | none | Module 13_lru_cache_store passed in 1.28s (retries: 0). |
| new_5 | `14_matrix_ops` | PASS | yes | 0 | no | 32.88 | none | Module 14_matrix_ops passed in 1.41s (retries: 0). |
| new_5 | `15_event_bus` | FAIL | no | 3 | no | 73.25 | bad_test | Module 15_event_bus failed after 3 fix attempts. Last error (test_failure): AttributeError: 'EventBu |
