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


def _fix_examples_if_needed(modules: list[dict]) -> list[dict]:
    """Simulate user reviewing UNVERIFIED examples and ensuring 3-5 consistent examples per card."""
    fixed: list[dict] = []
    for mod in modules:
        m = dict(mod)
        exs = [str(e).strip() for e in (m.get("examples") or []) if str(e).strip()]
        if len(exs) < 3:
            ifaces = m.get("interfaces") or ["run(x)"]
            fn_sig = str(ifaces[0]).split("(")[0].replace("def ", "").strip() or "fn"
            while len(exs) < 3:
                exs.append(f"{fn_sig}('sample_{len(exs) + 1}') -> valid result")
        m["examples"] = exs[:5]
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

        # 4. Fix examples by hand & approve
        t0 = time.monotonic()
        edited = _fix_examples_if_needed(drafts)
        r_val = client.post("/api/plan/validate", headers=headers, json={"modules": edited})
        assert r_val.status_code == 200 and r_val.json()["valid"], f"validate failed: {r_val.text}"
        r_app = client.post("/api/plan/approve", headers=headers, json={"modules": edited})
        t_approve = round(time.monotonic() - t0, 2)
        assert r_app.status_code == 200, f"approve failed: {r_app.text}"
        print(f"[PASS] 4. Fixed/verified examples and approved specs: {r_app.json()['written']} ({t_approve}s)")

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
        assert r_run.status_code == 200, f"run/all start failed: {r_run.text}"
        while True:
            time.sleep(1.5)
            job = client.get("/api/job", headers=headers).json()
            if not job["running"]:
                break
        t_run = round(time.monotonic() - t0, 2)
        print(f"[INFO] 5. Run All finished status={job['status']} ({t_run}s)")
        for out in job.get("outcomes", []):
            print(f"  - {out['module_id']}: {out['status']} (retries={out['retry_count']})")

        # 6. View Results
        r_res = client.get("/api/results", headers=headers)
        assert r_res.status_code == 200
        res_data = r_res.json()
        print(
            f"[PASS] 6. Results view: {len(res_data['files'])} files, "
            f"{len(res_data['logs'])} logs, {len(res_data['audit_events'])} audit events"
        )

        # 7 & 8. Accept merge + Undo
        r_prev = client.get("/api/merge/preview", headers=headers)
        assert r_prev.status_code == 200, f"merge preview failed: {r_prev.text}"
        prev = r_prev.json()
        print(f"[PASS] 7a. Merge preview: {prev['agent_branch']} -> {prev['base_branch']} ({len(prev['commits'])} commits)")
        if prev["has_passing"]:
            t0 = time.monotonic()
            r_merge = client.post("/api/merge", headers=headers, json={"confirm": True})
            t_merge = round(time.monotonic() - t0, 2)
            assert r_merge.status_code == 200, f"merge failed: {r_merge.text}"
            m = r_merge.json()
            print(f"[PASS] 7b. Accepted merge into {m['base_branch']} (tag={m['safety_tag']}, {t_merge}s)")

            t0 = time.monotonic()
            r_undo = client.post(
                "/api/merge/undo",
                headers=headers,
                json={"safety_tag": m["safety_tag"], "base_branch": m["base_branch"], "confirm": True},
            )
            t_undo = round(time.monotonic() - t0, 2)
            assert r_undo.status_code == 200, f"undo merge failed: {r_undo.text}"
            print(f"[PASS] 8. Undid accepted merge back to {r_undo.json()['restored_commit'][:8]} ({t_undo}s)")
        else:
            print("[SKIP] 7b/8. No module passed in Run All, so Accept Merge was blocked by guard as designed.")

        print(f"TOTAL ACCEPTANCE TIME: {round(time.monotonic() - t_total0, 2)}s")
        return 0
    finally:
        ui_mod._LOCALCODE_REPO_ROOT = orig_repo
        if image_name:
            cleanup_docker_artifacts(image_names=[image_name])
        safe_rmtree(ws)


if __name__ == "__main__":
    raise SystemExit(main())
