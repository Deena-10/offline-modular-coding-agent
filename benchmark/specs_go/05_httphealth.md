# Module: HTTP Health & Echo API
Language: go
## Goal
Provide an in-process HTTP mux with `/health` and `/echo` endpoints tested via `net/http/httptest`.
## Files
- create: pkg/api/health.go
- tests: pkg/api/health_test.go
## Allowed imports
- encoding/json
- net/http
- strings
## Interfaces
- func NewMux() *http.ServeMux
## Depends on
- (none)
## Acceptance criteria
- `GET /health` returns status 200 and JSON `{"status":"ok"}`.
- `POST /echo` reads JSON `{"msg":"..."}`, trims `msg`, returns 400 if `msg` is empty or invalid JSON, else returns 200 `{"echo":"<trimmed>"}`.
## Examples
- GET /health -> 200, {"status":"ok"}
- POST /echo {"msg":" hi "} -> 200, {"echo":"hi"}
- POST /echo {"msg":"  "} -> 400
