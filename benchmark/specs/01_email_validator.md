# Module: Email validator
## Goal
Validate and normalize email addresses using standard string checks.
## Files
- create: src/bench/email_validator.py
- tests: tests/test_email_validator.py
## Allowed imports
- re, typing
## Interfaces
- def normalize_email(email: str) -> str
- def validate_email(email: str) -> bool
## Depends on
- (none)
## Acceptance criteria
- normalize_email strips surrounding whitespace and lowercases the email
- validate_email returns True for valid emails and False for empty, missing @/domain/TLD, trailing dot, or spaces
## Examples
- normalize_email("  User@Example.COM ") -> "user@example.com"
- validate_email("User@Example.COM") -> True
- validate_email("a@b") -> False
- validate_email("user@example.") -> False
- validate_email("user name@example.com") -> False
