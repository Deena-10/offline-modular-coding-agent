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
