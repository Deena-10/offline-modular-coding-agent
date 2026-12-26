# Module: Slugify
Language: javascript
## Goal
Convert arbitrary text into a lowercase hyphen-separated URL slug.
## Files
- create: src/slugify.ts
- tests: tests/slugify.test.ts
## Allowed imports
- vitest
## Interfaces
- export function slugify(input: string): string
## Depends on
- (none)
## Acceptance criteria
- Lowercases ASCII letters and digits; runs of spaces or punctuation become a single `-`, with no leading or trailing `-`.
- Empty or punctuation-only input returns `""`.
## Examples
- slugify("Hello World") -> "hello-world"
- slugify("  Node 22!  ") -> "node-22"
- slugify("---Test---") -> "test"
- slugify("") -> ""
