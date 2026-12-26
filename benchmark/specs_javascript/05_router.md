# Module: In-Process API Handler
Language: javascript
## Goal
Provide an in-process HTTP-style request handler `handleRequest(req)` supporting `/health` and `/echo` routes without opening network sockets.
## Files
- create: src/router.ts
- tests: tests/router.test.ts
## Allowed imports
- vitest
## Interfaces
- export interface ApiRequest { method: string; path: string; body?: { msg?: string } }
- export interface ApiResponse { status: number; body: Record<string, unknown> }
- export function handleRequest(req: ApiRequest): ApiResponse
## Depends on
- (none)
## Acceptance criteria
- `GET /health` returns `{ status: 200, body: { status: "ok" } }`.
- `POST /echo` trims `req.body?.msg`; returns `{ status: 400, body: { error: "empty" } }` if missing/blank, else `{ status: 200, body: { echo: trimmed } }`.
- Unknown routes return `{ status: 404, body: { error: "not_found" } }`.
## Examples
- handleRequest({ method: "GET", path: "/health" }) -> { status: 200, body: { status: "ok" } }
- handleRequest({ method: "POST", path: "/echo", body: { msg: " hi " } }) -> { status: 200, body: { echo: "hi" } }
- handleRequest({ method: "POST", path: "/echo", body: { msg: "  " } }) -> { status: 400, body: { error: "empty" } }
- handleRequest({ method: "GET", path: "/nope" }) -> { status: 404, body: { error: "not_found" } }
