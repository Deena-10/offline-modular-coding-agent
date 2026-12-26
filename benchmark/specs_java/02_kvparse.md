# Module: KV Parser
Language: java
## Goal
Parse a single `key=value` string into a trimmed two-element array `[key, value]`, throwing `IllegalArgumentException` on invalid input.
## Files
- create: src/main/java/com/bench/KvParser.java
- tests: src/test/java/com/bench/KvParserTest.java
## Allowed imports
- java.util.*
## Interfaces
- public static String[] parseKv(String line)
## Depends on
- (none)
## Acceptance criteria
- Splits on the first `=` only so values containing `=` are preserved.
- Trims surrounding whitespace from both key and value.
- Throws `IllegalArgumentException` if `line` is null, lacks `=`, or has an empty trimmed key.
## Examples
- KvParser.parseKv("host=localhost") -> ["host", "localhost"]
- KvParser.parseKv("  token = abc=123  ") -> ["token", "abc=123"]
- KvParser.parseKv("=val") -> throws IllegalArgumentException
- KvParser.parseKv("noequals") -> throws IllegalArgumentException
