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
- slugify lowercases, replaces runs of non-alphanumeric chars with "-", and strips leading/trailing hyphens
- truncate_words returns text unchanged if len(text) <= max_chars
- truncate_words keeps whole words plus "..." within max_chars when possible (never splitting a word)
## Examples
- slugify("Hello, World! 2026") -> "hello-world-2026"
- slugify("  --A__B--  ") -> "a-b"
- truncate_words("Hello world", 20) -> "Hello world"
- truncate_words("Hello world from python", 15) -> "Hello world..."
