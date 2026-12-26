# Module: In-Process Router
Language: java
## Goal
Provide an in-process request/response router (`handle(method, path, body)`) with `/health` and `/echo` routes (no real network sockets).
## Files
- create: src/main/java/com/bench/ApiRouter.java
- tests: src/test/java/com/bench/ApiRouterTest.java
## Allowed imports
- java.util.*
## Interfaces
- public record Response(int status, String body)
- public static Response handle(String method, String path, String body)
## Depends on
- (none)
## Acceptance criteria
- `GET /health` returns `Response(200, "{\"status\":\"ok\"}")`.
- `POST /echo` trims `body`; returns `Response(400, "{\"error\":\"empty\"}")` if null/blank, else `Response(200, "{\"echo\":\"" + trimmed + "\"}")`.
- Any other route returns `Response(404, "{\"error\":\"not_found\"}")`.
## Examples
- ApiRouter.handle("GET", "/health", "") -> Response(200, "{\"status\":\"ok\"}")
- ApiRouter.handle("POST", "/echo", "  hi  ") -> Response(200, "{\"echo\":\"hi\"}")
- ApiRouter.handle("POST", "/echo", "   ") -> Response(400, "{\"error\":\"empty\"}")
- ApiRouter.handle("GET", "/missing", "") -> Response(404, "{\"error\":\"not_found\"}")
