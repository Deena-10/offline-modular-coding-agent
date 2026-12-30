# Module: Slugify
Language: rust
## Goal
Convert arbitrary text into a lowercase hyphen-separated URL slug in `src/lib.rs`.
## Files
- create: src/lib.rs
- tests: tests/slugify_test.rs
## Allowed imports
- std
## Interfaces
- pub fn slugify(input: &str) -> String
## Depends on
- (none)
## Acceptance criteria
- Keeps lowercase ASCII letters and digits; runs of spaces or punctuation become a single `-`, with no leading or trailing `-`.
- Empty or punctuation-only input returns `""`.
## Examples
- slugify("Hello World") -> "hello-world"
- slugify("  Rust 1.83!  ") -> "rust-1-83"
- slugify("---Test---") -> "test"
- slugify("") -> ""
