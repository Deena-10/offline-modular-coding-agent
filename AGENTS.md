# LocalCode Project Rules

Never create, modify, delete or read anything outside D:\Local Code Agent\. Ask the user first if a task seems to need it.

## C: Drive Permission Rule (Standing Rule)
Before you do ANYTHING on the C: drive, STOP and ask me for permission first. This includes reading, creating, modifying, deleting, installing, or running a command that touches C:, including C:\Users, AppData, Program Files, system temp, caches (npm, cargo, pip), the registry, and the Start Menu. Your request must state clearly:
  (a) the exact path or command,
  (b) what it will do, in plain words,
  (c) why it is needed,
  (d) whether it changes anything (and whether it can be undone),
  (e) the safest alternative, if one exists (for example, using a folder inside D:\Local Code Agent\).
Do not proceed until I answer yes. A "yes" covers only that one action.

## Test and Benchmark Workspace Isolation
- All temporary workspaces, scratch repos, and pytest `tmp_path` (`--basetemp=.test_workspaces/pytest`) MUST be created only inside `D:\Local Code Agent\.test_workspaces\`.
- Never write temporary projects to a drive root (`D:\`, `C:\`), the OS temp directory (`%TEMP%`), or the user home folder.
- Always clean up temporary workspaces (and any `localcode-*` Docker containers/images created by tests) in `try`/`finally` or fixture teardown, using `localcode.test_guard` so path guards and Windows read-only `.git` cleanup are enforced.
