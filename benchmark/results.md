# Benchmark Results

- Date (UTC): 2026-12-15T14:27:48.407478+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`)
- First-try pass rate: **5/10 (50.0%)**
- Pass rate after fixes: **5/10 (50.0%)**
- Average fix attempts: **1.50**
- Average time per module: **41.41s** (total: 414.13s)
- Failure categories: `{'wrong_logic': 5}`

| Module | Status | First Try | Fix Retries | Escalated | Time (s) | Category | Notes |
|---|---|---|---:|---|---:|---|---|
| `01_email_validator` | passing | yes | 0 | no | 16.03 | none | Module 01_email_validator passed in 1.44s (retries: 0). |
| `02_task_model` | passing | yes | 0 | no | 17.58 | none | Module 02_task_model passed in 1.53s (retries: 0). |
| `03_slugify_util` | failed | no | 3 | no | 31.55 | wrong_logic | Module 03_slugify_util failed after 3 fix attempts. Last error (test_failure): AssertionError: asser |
| `04_memory_repo` | passing | yes | 0 | no | 24.58 | none | Module 04_memory_repo passed in 1.42s (retries: 0). |
| `05_cli_kv_parser` | failed | no | 3 | yes | 62.91 | wrong_logic | Module 05_cli_kv_parser failed after 3 fix attempts. Last error (test_failure): Failed: DID NOT RAIS |
| `06_json_file_store` | passing | yes | 0 | no | 32.83 | none | Module 06_json_file_store passed in 1.81s (retries: 0). |
| `07_rate_limiter` | failed | no | 3 | yes | 73.39 | wrong_logic | Module 07_rate_limiter failed after 3 fix attempts. Last error (test_failure): AssertionError: asser |
| `08_csv_summary` | failed | no | 3 | yes | 60.89 | wrong_logic | Module 08_csv_summary failed after 3 fix attempts. Last error (test_failure): AssertionError: assert |
| `09_retry_backoff` | failed | no | 3 | yes | 72.34 | wrong_logic | Module 09_retry_backoff failed after 3 fix attempts. Last error (test_failure): assert [0.1] == [0.1 |
| `10_invoice_calc` | passing | yes | 0 | no | 22.03 | none | Module 10_invoice_calc passed in 2.66s (retries: 0). |
