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
- validate_email returns True for "User@Example.COM" and False for "", "abc", "a@b", "@example.com", "user@example.", and emails with spaces
