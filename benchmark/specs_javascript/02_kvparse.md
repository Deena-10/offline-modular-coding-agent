# Module: KV Parser
Language: javascript
## Goal
Parse a single `key=value` string into `{ key, value }`, throwing an `Error` on malformed lines.
## Files
- create: src/kvparse.ts
- tests: tests/kvparse.test.ts
## Allowed imports
- vitest
## Interfaces
- export function parseKv(line: string): { key: string; value: string }
## Depends on
- (none)
## Acceptance criteria
- Splits on the first `=` only so values containing `=` are preserved.
- Trims surrounding whitespace from both `key` and `value`.
- Throws `Error` if `=` is missing or trimmed `key` is empty.
## Examples
- parseKv("host=localhost") -> { key: "host", value: "localhost" }
- parseKv("  token = abc=123  ") -> { key: "token", value: "abc=123" }
- parseKv("=val") -> throws Error
- parseKv("noequals") -> throws Error
