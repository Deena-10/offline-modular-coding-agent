# Module: Semantic version comparator
## Goal
Parse and compare major.minor.patch semantic version strings.
## Files
- create: src/bench/semver.py
- tests: tests/test_semver.py
## Allowed imports
- dataclasses, re, typing
## Interfaces
- class SemVer(major: int, minor: int, patch: int)
- def parse_semver(version: str) -> SemVer
- def compare_semver(a: str, b: str) -> int
## Depends on
- (none)
## Acceptance criteria
- parse_semver parses "1.2.3" (and optional leading "v" like "v1.2.3") into SemVer(1, 2, 3)
- parse_semver raises ValueError for negative numbers, leading zeros like "01.2.3", or invalid formats like "1.2"
- compare_semver returns -1 when a < b, 0 when a == b, and 1 when a > b
