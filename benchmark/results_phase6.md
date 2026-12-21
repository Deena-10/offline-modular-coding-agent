# Phase 6 Benchmark Results: Planner & Reviewer

- Updated (UTC): 2026-12-21T15:55:42.200351+00:00
- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`)

## Reviewer OFF vs Reviewer ON (15 Specs, 3 Runs Each)

| Mode | First-Try | Pass After Fixes | Avg Fix Attempts | Avg Time/Module | Failure Categories |
|---|---|---|---:|---:|---|
| **Reviewer OFF (3 runs)** | **21/45 (46.7%)** | **30/45 (66.7%)** | 1.11 | 39.09s | `{'bad_code': 7, 'fixer_no_change': 3, 'patch_failed': 5}` |
| Reviewer OFF (3 runs) Run 1 | 6/15 (40.0%) | 10/15 (66.7%) | 1.13 | 41.60s | `{'bad_code': 2, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Reviewer OFF (3 runs) Run 2 | 8/15 (53.3%) | 10/15 (66.7%) | 1.07 | 37.00s | `{'fixer_no_change': 1, 'bad_code': 3, 'patch_failed': 1}` |
| Reviewer OFF (3 runs) Run 3 | 7/15 (46.7%) | 10/15 (66.7%) | 1.13 | 38.68s | `{'fixer_no_change': 1, 'bad_code': 2, 'patch_failed': 2}` |
| **Reviewer ON (3 runs)** | **20/45 (44.4%)** | **30/45 (66.7%)** | 1.02 | 39.54s | `{'fixer_no_change': 3, 'bad_code': 5, 'patch_failed': 7}` |
| Reviewer ON (3 runs) Run 1 | 7/15 (46.7%) | 10/15 (66.7%) | 0.93 | 40.34s | `{'fixer_no_change': 1, 'bad_code': 1, 'patch_failed': 3}` |
| Reviewer ON (3 runs) Run 2 | 5/15 (33.3%) | 10/15 (66.7%) | 1.20 | 40.50s | `{'bad_code': 2, 'fixer_no_change': 1, 'patch_failed': 2}` |
| Reviewer ON (3 runs) Run 3 | 8/15 (53.3%) | 10/15 (66.7%) | 0.93 | 37.77s | `{'fixer_no_change': 1, 'bad_code': 2, 'patch_failed': 2}` |

## Planner Evaluation (5 Sample Feature Requests)

- Plans passing deterministic validator: **5/5**
- Feature requests whose generated modules all pass: **0/5** (total modules passed: **1/7**)

| Feature | Plan Valid | Modules Passed | All Passed | Time (s) | Notes |
|---|---|---:|---|---:|---|
| `feat_01_password_policy` | yes | 0/1 | no | 55.83 | - |
| `feat_02_temp_converter` | yes | 0/1 | no | 109.72 | - |
| `feat_03_bookmark_store` | yes | 0/1 | no | 74.59 | - |
| `feat_04_markdown_toc` | yes | 0/2 | no | 101.73 | - |
| `feat_05_wallet_ledger` | yes | 1/2 | no | 121.66 | - |
