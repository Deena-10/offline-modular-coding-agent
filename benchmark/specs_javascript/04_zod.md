# Module: User Schema Validator
Language: javascript
## Goal
Validate user registration payloads using `zod`.
## Files
- create: src/validator.ts
- tests: tests/validator.test.ts
## Allowed imports
- zod
- vitest
## Interfaces
- export interface UserInput { email: string; age: number }
- export function validateUser(data: unknown): UserInput
## Depends on
- (none)
## Acceptance criteria
- Uses `zod` to validate `email` as a valid email string and `age` as an integer `>= 18`.
- Throws an `Error` when validation fails, otherwise returns `{ email, age }`.
## Examples
- validateUser({ email: "a@example.com", age: 21 }) -> { email: "a@example.com", age: 21 }
- validateUser({ email: "bad", age: 21 }) -> throws Error
- validateUser({ email: "a@example.com", age: 16 }) -> throws Error
