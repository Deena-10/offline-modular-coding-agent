# Module: Text Abbreviator
Language: java
## Goal
Abbreviate and normalize text using `org.apache.commons.lang3.StringUtils`.
## Files
- create: src/main/java/com/bench/TextHelper.java
- tests: src/test/java/com/bench/TextHelperTest.java
## Allowed imports
- org.apache.commons.lang3.StringUtils
## Interfaces
- public static String summarize(String text, int maxWidth)
## Depends on
- (none)
## Acceptance criteria
- Normalizes whitespace via `StringUtils.normalizeSpace(text)` and returns `""` if null or blank.
- Truncates with `StringUtils.abbreviate(normalized, maxWidth)` when `maxWidth >= 4`, else throws `IllegalArgumentException`.
## Examples
- TextHelper.summarize("  Hello   Java   World  ", 12) -> "Hello Jav..."
- TextHelper.summarize("Hi", 10) -> "Hi"
- TextHelper.summarize("   ", 10) -> ""
- TextHelper.summarize("abc", 2) -> throws IllegalArgumentException
