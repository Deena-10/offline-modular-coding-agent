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
- header-only CSV (no data rows) raises ValueError
- non-numeric cell value raises ValueError
## Examples
- summarize_csv("name,score\na,10\nb,20\nc,30\n", "score") -> ColumnSummary(count=3, total=60.0, minimum=10.0, maximum=30.0, average=20.0)
- summarize_csv("name,score\na,10\n", "missing") -> raises KeyError
- summarize_csv("name,score\n", "score") -> raises ValueError
- summarize_csv("name,score\na,abc\n", "score") -> raises ValueError
