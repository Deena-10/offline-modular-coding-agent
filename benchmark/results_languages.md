# Multi-Language Benchmark Results

## GO Benchmark (3 runs, Docker sandbox)
- Date (UTC): 2026-12-26T10:13:20.292707+00:00
- Rating: **experimental** (2/24 = 8.3%)
- Standalone+Backend (5 specs x 3): **1/15**
- 3-Module Chain (3 specs x 3): **1/9**
- Avg Time/Module: **89.07s**
- Failure Categories: `{'patch_failed': 9, 'import_error': 6, 'blocked_by_dep': 5, 'bad_code': 1, 'fixer_no_change': 1}`
- Image Sizes: base=`352.9 MB`, project=`353.2 MB`

## JAVA Benchmark (3 runs, Docker sandbox)
- Date (UTC): 2026-12-26T14:06:00.947774+00:00
- Rating: **supported** (12/24 = 50.0%)
- Standalone+Backend (5 specs x 3): **6/15**
- 3-Module Chain (3 specs x 3): **6/9**
- Avg Time/Module: **74.65s**
- Failure Categories: `{'bad_code': 6, 'import_error': 1, 'fixer_no_change': 5}`
- Image Sizes: base=`842.5 MB`, project=`929.1 MB`

## JAVASCRIPT Benchmark (3 runs, Docker sandbox)
- Date (UTC): 2026-12-26T15:02:36.787350+00:00
- Rating: **experimental** (11/24 = 45.8%)
- Standalone+Backend (5 specs x 3): **8/15**
- 3-Module Chain (3 specs x 3): **3/9**
- Avg Time/Module: **53.71s**
- Failure Categories: `{'fixer_no_change': 3, 'patch_failed': 5, 'bad_code': 2, 'blocked_by_dep': 3}`
- Image Sizes: base=`555.7 MB`, project=`678.6 MB`

## REACT Benchmark (3 runs, Docker sandbox)
- Date (UTC): 2026-12-26T15:55:43.825323+00:00
- Rating: **experimental** (8/24 = 33.3%)
- Standalone+Backend (5 specs x 3): **5/15**
- 3-Module Chain (3 specs x 3): **3/9**
- Avg Time/Module: **56.41s**
- Failure Categories: `{'fixer_no_change': 8, 'patch_failed': 5, 'blocked_by_dep': 3}`
- Image Sizes: base=`751.5 MB`, project=`903.6 MB`

## RUST Benchmark (3 runs, Docker sandbox)
- Date (UTC): 2026-12-30T14:26:20.384937+00:00
- Rating: **experimental** (10/24 = 41.7%)
- Standalone+Backend (5 specs x 3): **9/15**
- 3-Module Chain (3 specs x 3): **1/9**
- Avg Time/Module: **47.42s**
- Failure Categories: `{'bad_code': 4, 'fixer_no_change': 2, 'import_error': 3, 'blocked_by_dep': 5}`
- Image Sizes: base=`1057.6 MB`, project=`1058.0 MB`
