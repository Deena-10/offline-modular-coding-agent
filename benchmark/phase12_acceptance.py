"""Live Phase 12 acceptance test inside D:\\Local Code Agent\\.test_workspaces\\ (real Ollama + real Docker)."""

from __future__ import annotations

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


def _apply_handwritten_examples(modules: list[dict]) -> list[dict]:
    """Replace AI-drafted examples with hand-written verified examples while keeping Planner ids/files/deps."""
    m1_examples = [
        "normalize_text('  Hello World ') -> 'hello-world'",
        "normalize_text('A  B') -> 'a-b'",
        "normalize_text('') -> ''",
    ]
    m2_examples = [
        "make_slug('My Title') -> 'my-title'",
        "make_slug('My Title', prefix='post') -> 'post-my-title'",
        "make_slug('') -> ''",
    ]
    fixed: list[dict] = []
    for idx, mod in enumerate(modules):
        m = dict(mod)
        if idx == 0:
            m["examples"] = list(m1_examples)
        elif idx == 1:
            m["examples"] = list(m2_examples)
        fixed.append(m)
    return fixed


def main() -> int:
    ws = safe_make_workspace(prefix="p12_accept_")
    image_name = ""
    t_total0 = time.monotonic()

    orig_repo = ui_mod._LOCALCODE_REPO_ROOT
    fake_repo = ws / "_fake_repo"
    fake_repo.mkdir()
    ui_mod._LOCALCODE_REPO_ROOT = fake_repo.resolve()

    try:
        token = "accept-token-phase12"
        headers = {"X-Localcode-Token": token, "Origin": "http://127.0.0.1:8765"}
        app = create_app(None, desktop_mode=True, auth_token=token, bound_port=8765)
        client = TestClient(app, base_url="http://127.0.0.1:8765")

        # 1. New project via /api/project/new
        t0 = time.monotonic()
        parent_dir = ws / "parent"
        parent_dir.mkdir()
        r_new = client.post(
            "/api/project/new",
            headers=headers,
            json={"parent_dir": str(parent_dir), "name": "slug_demo", "confirmed": True},
        )
        t_new = round(time.monotonic() - t0, 2)
        assert r_new.status_code == 200, f"new project failed: {r_new.text}"
        proj_root = Path(r_new.json()["project_root"])
        image_name = default_docker_image_name(proj_root)
        print(f"[PASS] 1. New project created at {proj_root} ({t_new}s)")

        # 2. Ready? health check + Build sandbox image
        t0 = time.monotonic()
        r_build = client.post("/api/sandbox/build", headers=headers)
        t_build = round(time.monotonic() - t0, 2)
        assert r_build.status_code == 200, f"sandbox build failed: {r_build.text}"
        health = r_build.json()["health"]
        print(
            f"[{'PASS' if health['ready_for_run'] else 'WARN'}] 2. Built sandbox image {image_name} "
            f"(ready_for_run={health['ready_for_run']}, {t_build}s)"
        )
        if not health["ready_for_run"]:
            print("  missing:", health["missing_requirements"])

        # 3. Draft 2 chained modules in Chat/Plan
        t0 = time.monotonic()
        prompt = (
            "Build a 2-module Python text slug library (stdlib only): "
            "Module 1 (src/slug/normalizer.py + tests/test_normalizer.py) provides normalize_text(text: str) -> str "
            "that lowercases, strips, and replaces spaces with single hyphens. "
            "Module 2 (src/slug/builder.py + tests/test_builder.py) depends on Module 1 and provides "
            "make_slug(title: str, prefix: str = '') -> str using normalize_text."
        )
        r_plan = client.post(
            "/api/plan",
            headers=headers,
            json={"feature": prompt, "yes_dirty": False},
        )
        t_plan = round(time.monotonic() - t0, 2)
        assert r_plan.status_code == 200, f"plan failed: {r_plan.text}"
        drafts = r_plan.json()["modules"]
        print(f"[PASS] 3. Chat/Plan drafted {len(drafts)} module(s) ({t_plan}s)")
        for d in drafts:
            print(f"  - {d['id']} | deps={d.get('depends_on')} | examples={len(d.get('examples', []))} | warn={d.get('warning')}")

        # 4. Apply hand-written verified examples & approve
        t0 = time.monotonic()
        edited = _apply_handwritten_examples(drafts)
        print("[INFO] 4a. Final examples applied to Planner cards:")
        for d in edited:
            print(f"  - {d['id']}: {d['examples']}")
        r_val = client.post("/api/plan/validate", headers=headers, json={"modules": edited})
        if r_val.status_code != 200 or not r_val.json()["valid"]:
            print(f"[FAIL] 4. Plan validation failed ({round(time.monotonic() - t0, 2)}s): {r_val.text}")
            return 1
        r_app = client.post("/api/plan/approve", headers=headers, json={"modules": edited})
        t_approve = round(time.monotonic() - t0, 2)
        if r_app.status_code != 200:
            print(f"[FAIL] 4. Approve failed ({t_approve}s): {r_app.text}")
            return 1
        print(f"[PASS] 4. Approved specs saved: {r_app.json()['written']} ({t_approve}s)")

        # Verify nothing ran automatically before Run
        assert client.get("/api/job", headers=headers).json()["running"] is False

        # 4b. Read-only Ask check
        t0 = time.monotonic()
        r_ask = client.post(
            "/api/chat/ask",
            headers=headers,
            json={"question": "What does requirements.txt contain?", "files": ["requirements.txt"], "history": []},
        )
        t_ask = round(time.monotonic() - t0, 2)
        print(f"[{'PASS' if r_ask.status_code == 200 else 'FAIL'}] 4b. Chat/Ask read-only ({t_ask}s): {r_ask.json().get('answer', '')[:100]!r}")

        # 5. Run all with Docker
        t0 = time.monotonic()
        r_run = client.post("/api/run/all", headers=headers, json={})
        if r_run.status_code != 200:
            print(f"[FAIL] 5. Run All start failed ({round(time.monotonic() - t0, 2)}s): {r_run.text}")
            return 1
        while True:
            time.sleep(1.5)
            job = client.get("/api/job", headers=headers).json()
            if not job["running"]:
                break
        t_run = round(time.monotonic() - t0, 2)
        run_ok = job["status"] == "passing"
        print(f"[{'PASS' if run_ok else 'FAIL'}] 5. Run All finished status={job['status']} ({t_run}s)")
        if job.get("error"):
            print(f"  job_error: {job['error']}")
        for out in job.get("outcomes", []):
            rep = str(out.get("report", "")).splitlines()[0] if out.get("report") else ""
            print(f"  - {out['module_id']}: {out['status']} (retries={out['retry_count']}) {rep}")

        # 6. View Results
        t0 = time.monotonic()
        r_res = client.get("/api/results", headers=headers)
        t_res = round(time.monotonic() - t0, 2)
        if r_res.status_code != 200:
            print(f"[FAIL] 6. Results view failed ({t_res}s): {r_res.text}")
            return 1
        res_data = r_res.json()
        print(
            f"[PASS] 6. Results view: {len(res_data['files'])} files, "
            f"{len(res_data['logs'])} logs, {len(res_data['audit_events'])} audit events ({t_res}s)"
        )

        # 7 & 8. Accept merge + Undo
        t0 = time.monotonic()
        r_prev = client.get("/api/merge/preview", headers=headers)
        t_prev = round(time.monotonic() - t0, 2)
        if r_prev.status_code != 200:
            print(f"[FAIL] 7a. Merge preview failed ({t_prev}s): {r_prev.text}")
            return 1
        prev = r_prev.json()
        print(f"[PASS] 7a. Merge preview: {prev['agent_branch']} -> {prev['base_branch']} ({len(prev['commits'])} commits, {t_prev}s)")

        if not run_ok or not prev["has_passing"]:
            print("[FAIL] 7b/8. Run All did not pass, so Accept Merge cannot complete acceptance.")
            print(f"TOTAL ACCEPTANCE TIME: {round(time.monotonic() - t_total0, 2)}s")
            return 1

        t0 = time.monotonic()
        r_merge = client.post("/api/merge", headers=headers, json={"confirm": True})
        t_merge = round(time.monotonic() - t0, 2)
        if r_merge.status_code != 200:
            print(f"[FAIL] 7b. Accept merge failed ({t_merge}s): {r_merge.text}")
            return 1
        m = r_merge.json()
        print(f"[PASS] 7b. Accepted merge into {m['base_branch']} (tag={m['safety_tag']}, {t_merge}s)")

        t0 = time.monotonic()
        r_undo = client.post(
            "/api/merge/undo",
            headers=headers,
            json={"safety_tag": m["safety_tag"], "base_branch": m["base_branch"], "confirm": True},
        )
        t_undo = round(time.monotonic() - t0, 2)
        if r_undo.status_code != 200:
            print(f"[FAIL] 8. Undo merge failed ({t_undo}s): {r_undo.text}")
            return 1
        print(f"[PASS] 8. Undid accepted merge back to {r_undo.json()['restored_commit'][:8]} ({t_undo}s)")

        print(f"TOTAL ACCEPTANCE TIME: {round(time.monotonic() - t_total0, 2)}s")
        return 0
    finally:
        ui_mod._LOCALCODE_REPO_ROOT = orig_repo
        if image_name:
            cleanup_docker_artifacts(image_names=[image_name])
        safe_rmtree(ws)


if __name__ == "__main__":
    raise SystemExit(main())
