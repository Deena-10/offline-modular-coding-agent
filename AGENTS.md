# LocalCode Project Rules

Never create, modify, delete or read anything outside D:\Local Code Agent\. Ask the user first if a task seems to need it.

## Test and Benchmark Workspace Isolation
- All temporary workspaces, scratch repos, and pytest `tmp_path` (`--basetemp=.test_workspaces/pytest`) MUST be created only inside `D:\Local Code Agent\.test_workspaces\`.
- Never write temporary projects to a drive root (`D:\`, `C:\`), the OS temp directory (`%TEMP%`), or the user home folder.
- Always clean up temporary workspaces (and any `localcode-*` Docker containers/images created by tests) in `try`/`finally` or fixture teardown, using `localcode.test_guard` so path guards and Windows read-only `.git` cleanup are enforced.
