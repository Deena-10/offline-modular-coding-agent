# Module: Slugify utility
## Goal
Provide URL slug generation and word-boundary truncation helpers.
## Files
- create: src/bench/slugify_util.py
- tests: tests/test_slugify_util.py
## Allowed imports
- re, typing
## Interfaces
- def slugify(text: str) -> str
- def truncate_words(text: str, max_chars: int) -> str
## Depends on
- (none)
## Acceptance criteria
- slugify("Hello, World! 2026") returns "hello-world-2026"
- slugify collapses consecutive separators and strips leading/trailing hyphens
- truncate_words returns text unchanged if len(text) <= max_chars, otherwise truncates without splitting a word and appends "..." when possible
