# Module: Fast Integer Formatter
Language: rust
## Goal
Format integers with a prefix using the `itoa` crate.
## Files
- create: src/lib.rs
- tests: tests/itoa_test.rs
## Allowed imports
- std
- itoa
## Interfaces
- pub fn format_tagged(tag: &str, value: i64) -> Result<String, String>
## Depends on
- (none)
## Acceptance criteria
- Trims `tag`; returns `Err(...)` if `tag` is empty after trimming.
- Uses `itoa::Buffer` to format `value` and returns `Ok(format!("{tag}:{num}"))`.
## Examples
- format_tagged("id", 42) -> Ok("id:42".into())
- format_tagged("  n ", -7) -> Ok("n:-7".into())
- format_tagged("  ", 1) -> Err(...)
