# Module: Prefixed UUID Token
Language: go
## Goal
Generate prefixed unique tokens using `github.com/google/uuid`.
## Files
- create: pkg/token/token.go
- tests: pkg/token/token_test.go
## Allowed imports
- errors
- strings
- github.com/google/uuid
## Interfaces
- func NewPrefixedID(prefix string) (string, error)
## Depends on
- (none)
## Acceptance criteria
- Trims `prefix`; returns an error if `prefix` is empty after trimming.
- Returns `<prefix>_<uuidv4>` where `<uuidv4>` is a valid UUID string from `uuid.NewString()`.
## Examples
- NewPrefixedID("usr") -> "usr_<36-char-uuid>", nil
- NewPrefixedID("  ord  ") -> "ord_<36-char-uuid>", nil
- NewPrefixedID("   ") -> "", error
