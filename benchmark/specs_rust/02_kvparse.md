# Module: KV Parser
Language: rust
## Goal
Parse a single `key=value` line into `(String, String)`, returning `Err` on malformed input.
## Files
- create: src/lib.rs
- tests: tests/kvparse_test.rs
## Allowed imports
- std
## Interfaces
- pub fn parse_kv(line: &str) -> Result<(String, String), String>
## Depends on
- (none)
## Acceptance criteria
- Splits on the first `=` only so values containing `=` are preserved.
- Trims surrounding whitespace from both key and value.
- Returns `Err(...)` if `=` is missing or trimmed key is empty.
## Examples
- parse_kv("host=localhost") -> Ok(("host".into(), "localhost".into()))
- parse_kv("  token = abc=123  ") -> Ok(("token".into(), "abc=123".into()))
- parse_kv("=val") -> Err(...)
- parse_kv("noequals") -> Err(...)
