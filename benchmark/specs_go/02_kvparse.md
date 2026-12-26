# Module: KV Parser
Language: go
## Goal
Parse a single `key=value` configuration line, trimming whitespace and rejecting malformed lines.
## Files
- create: pkg/kvparse/kvparse.go
- tests: pkg/kvparse/kvparse_test.go
## Allowed imports
- errors
- strings
## Interfaces
- func ParseKV(line string) (string, string, error)
## Depends on
- (none)
## Acceptance criteria
- Splits on the first `=` only so values containing `=` are preserved.
- Trims surrounding whitespace from both key and value.
- Returns an error if `=` is missing or the trimmed key is empty.
## Examples
- ParseKV("host=localhost") -> ("host", "localhost", nil)
- ParseKV("  token = abc=123  ") -> ("token", "abc=123", nil)
- ParseKV("=val") -> ("", "", error)
- ParseKV("noequals") -> ("", "", error)
