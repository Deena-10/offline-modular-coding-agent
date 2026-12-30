"""Step 14(c) API acceptance test for supported languages (Python + Java) inside .test_workspaces."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from localcode import ui as ui_mod
from localcode.sandbox import default_docker_image_name
from localcode.test_guard import cleanup_docker_artifacts, safe_make_workspace, safe_rmtree
from localcode.ui import create_app


def _run_java_acceptance() -> tuple[bool, list[str]]:
    ws = safe_make_workspace(prefix="p14_java_accept_")
    image_name = ""
    lines: list[str] = []
    orig_repo = ui_mod._LOCALCODE_REPO_ROOT
    fake_repo = ws / "_fake_repo"
    fake_repo.mkdir()
    ui_mod._LOCALCODE_REPO_ROOT = fake_repo.resolve()
    try:
        token = "accept-token-p14-java"
        headers = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
        app = create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
        client = TestClient(app, base_url="http://127.0.0.1:8765")

        # 1. Create Java project via /api/project/new and configure pom.xml + java language
        t0 = time.monotonic()
        r_new = client.post(
            "/api/project/new",
            json={"parent_dir": str(ws), "name": "java_accept_proj", "confirmed": True},
            headers=headers,
        )
        assert r_new.status_code == 200, r_new.text
        proj = ws / "java_accept_proj"
        (proj / "src" / "main" / "java" / "com" / "bench").mkdir(parents=True)
        (proj / "src" / "test" / "java" / "com" / "bench").mkdir(parents=True)
        (proj / "pom.xml").write_text(
            """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.bench</groupId>
  <artifactId>accept</artifactId>
  <version>1.0.0</version>
  <properties>
    <maven.compiler.source>22</maven.compiler.source>
    <maven.compiler.target>22</maven.compiler.target>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.11.0</version>
      <scope>test</scope>
    </dependency>
  </dependencies>
</project>
""",
            encoding="utf-8",
        )
        (proj / ".agent" / "config.yaml").write_text(
            "language: java\nsandbox: docker\nsource_dirs:\n  - src/main/java\ntest_dirs:\n  - src/test/java\n",
            encoding="utf-8",
        )
        (proj / ".gitignore").write_text(".agent/\ntarget/\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(proj), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "setup java pom"], cwd=str(proj), check=True, capture_output=True)
        lines.append(f"Java New Project: PASS ({time.monotonic()-t0:.2f}s)")

        # 2. Build sandbox image
        t0 = time.monotonic()
        r_sbx = client.post("/api/sandbox/build", headers=headers)
        assert r_sbx.status_code == 200, r_sbx.text
        image_name = r_sbx.json()["image_name"]
        lines.append(f"Java Sandbox Build: PASS ({time.monotonic()-t0:.2f}s) image={image_name}")

        # 3. Save spec via /api/specs
        t0 = time.monotonic()
        spec_md = (
            "# Module: SlugUtil\n"
            "Language: java\n"
            "## Goal\n"
            "Convert text to a lowercase hyphen-separated slug.\n"
            "## Files\n"
            "- create: src/main/java/com/bench/SlugUtil.java\n"
            "- tests: src/test/java/com/bench/SlugUtilTest.java\n"
            "## Allowed imports\n"
            "- java.util.*\n"
            "## Interfaces\n"
            "- public static String slugify(String input)\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- Lowercases ASCII letters and digits; runs of non-alphanumerics become single '-'; trims leading/trailing '-'.\n"
            "## Examples\n"
            '- SlugUtil.slugify("Hello World") -> "hello-world"\n'
            '- SlugUtil.slugify("  Java 22!  ") -> "java-22"\n'
            '- SlugUtil.slugify("") -> ""\n'
        )
        r_save = client.post(
            "/api/specs",
            json={"module_id": "01_slug", "markdown": spec_md},
            headers=headers,
        )
        assert r_save.status_code == 200, r_save.text
        lines.append(f"Java Save Spec: PASS ({time.monotonic()-t0:.2f}s)")

        # 4. Run module in Docker
        t0 = time.monotonic()
        r_run = client.post(
            "/api/run",
            json={"module_id": "01_slug", "yes_dirty": True, "confirm_writes": True},
            headers=headers,
        )
        assert r_run.status_code == 200, r_run.text
        job = {}
        for _ in range(180):
            time.sleep(1.0)
            job = client.get("/api/job", headers=headers).json()
            if not job.get("running"):
                break
        ok_run = job.get("status") == "passing"
        lines.append(f"Java Run Module: {'PASS' if ok_run else 'FAIL'} ({time.monotonic()-t0:.2f}s) status={job.get('status')}")
        if not ok_run:
            return False, lines

        # 5. Accept merge & undo
        t0 = time.monotonic()
        r_acc = client.post("/api/merge", json={"confirm": True}, headers=headers)
        assert r_acc.status_code == 200, r_acc.text
        m = r_acc.json()
        r_undo = client.post(
            "/api/merge/undo",
            json={"safety_tag": m["safety_tag"], "base_branch": m["base_branch"], "confirm": True},
            headers=headers,
        )
        assert r_undo.status_code == 200, r_undo.text
        lines.append(f"Java Accept+Undo Merge: PASS ({time.monotonic()-t0:.2f}s)")
        return True, lines
    except Exception as exc:
        lines.append(f"Java Acceptance ERROR: {exc}")
        return False, lines
    finally:
        ui_mod._LOCALCODE_REPO_ROOT = orig_repo
        targets = [image_name] if image_name else [default_docker_image_name(ws / "java_accept_proj")]
        cleanup_docker_artifacts(image_names=targets)
        safe_rmtree(ws)


if __name__ == "__main__":
    ok, report = _run_java_acceptance()
    for ln in report:
        print(ln)
    raise SystemExit(0 if ok else 1)
