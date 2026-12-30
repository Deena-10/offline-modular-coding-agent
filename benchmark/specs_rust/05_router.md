# Module: In-Process Router
Language: rust
## Goal
Provide an in-process HTTP-style request router `handle_request(method, path, body)` supporting `/health` and `/echo` without sockets.
## Files
- create: src/lib.rs
- tests: tests/router_test.rs
## Allowed imports
- std
## Interfaces
- pub struct ApiResponse { pub status: u16, pub body: String }
- pub fn handle_request(method: &str, path: &str, body: &str) -> ApiResponse
## Depends on
- (none)
## Acceptance criteria
- `("GET", "/health", _)` returns `ApiResponse { status: 200, body: "{\"status\":\"ok\"}".into() }`.
- `("POST", "/echo", body)` trims `body`; returns status `400` and `"{\"error\":\"empty\"}"` if blank, else status `200` and `format!("{{\"echo\":\"{}\"}}", trimmed)`.
- Any other route returns status `404` and `"{\"error\":\"not_found\"}"`.
## Examples
- handle_request("GET", "/health", "") -> status 200, body "{\"status\":\"ok\"}"
- handle_request("POST", "/echo", "  hi  ") -> status 200, body "{\"echo\":\"hi\"}"
- handle_request("POST", "/echo", "   ") -> status 400, body "{\"error\":\"empty\"}"
- handle_request("GET", "/other", "") -> status 404, body "{\"error\":\"not_found\"}"
