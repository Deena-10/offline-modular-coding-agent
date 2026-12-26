# Module: Slugify
Language: go
## Goal
Convert arbitrary text into a lowercase hyphen-separated URL slug.
## Files
- create: pkg/slug/slug.go
- tests: pkg/slug/slug_test.go
## Allowed imports
- strings
- unicode
## Interfaces
- func Slugify(input string) string
## Depends on
- (none)
## Acceptance criteria
- Lowercase ASCII letters and digits are kept; runs of spaces or punctuation become single `-`, with no leading or trailing `-`.
- Empty or punctuation-only input returns `""`.
## Examples
- Slugify("Hello World") -> "hello-world"
- Slugify("  Go   1.23!  ") -> "go-1-23"
- Slugify("---Test---") -> "test"
- Slugify("") -> ""
