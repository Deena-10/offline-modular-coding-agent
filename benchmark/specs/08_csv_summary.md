# Module: CSV summary
## Goal
Parse CSV text and compute sum, min, max, and average for a numeric column.
## Files
- create: src/bench/csv_summary.py
- tests: tests/test_csv_summary.py
## Allowed imports
- csv, dataclasses, io, typing
## Interfaces
- class ColumnSummary(count: int, total: float, minimum: float, maximum: float, average: float)
- def summarize_csv(csv_text: str, column: str) -> ColumnSummary
## Depends on
- (none)
## Acceptance criteria
- summarize_csv parses CSV with header and computes accurate count, total, minimum, maximum, average
- missing column raises KeyError
- empty data rows raises ValueError
- non-numeric cell value raises ValueError
