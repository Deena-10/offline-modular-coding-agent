# Module: Slugify
Language: java
## Goal
Convert arbitrary text into a lowercase hyphen-separated URL slug.
## Files
- create: src/main/java/com/bench/SlugUtil.java
- tests: src/test/java/com/bench/SlugUtilTest.java
## Allowed imports
- java.util.*
## Interfaces
- public static String slugify(String input)
## Depends on
- (none)
## Acceptance criteria
- Null or blank input returns `""`.
- Lowercases ASCII letters and digits; runs of non-alphanumeric characters become a single `-`, with no leading or trailing `-`.
## Examples
- SlugUtil.slugify("Hello World") -> "hello-world"
- SlugUtil.slugify("  Java 22!  ") -> "java-22"
- SlugUtil.slugify("---Test---") -> "test"
- SlugUtil.slugify("") -> ""
