"""Phase 6 benchmarks: Reviewer ON vs OFF (3 runs each) + 5 Planner feature requests."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from localcode.config import LocalCodeConfig
from localcode.llm.client import OllamaClient
from localcode.planner import PlanValidationError, plan_feature, write_approved_plan
from localcode.runner import run_all_modules
from localcode.test_guard import cleanup_stale_workspaces, safe_make_workspace, safe_rmtree
from localcode.workspace import init_project

from run_benchmark import NEW_SPECS_DIR, ORIG_SPECS_DIR, _run_suite, _summarize

BENCHMARK_DIR = Path(__file__).resolve().parent
RESULTS_PATH = BENCHMARK_DIR / "results_phase6.md"
STATE_CACHE_PATH = BENCHMARK_DIR / "phase6_cache.json"

FIVE_FEATURE_REQUESTS: list[tuple[str, str]] = [
    (
        "feat_01_password_policy",
        "Build a Python utility module that validates password strength (minimum length 8, uppercase, lowercase, digit) and returns clear validation errors.",
    ),
    (
        "feat_02_temp_converter",
        "Build a temperature conversion module with Celsius, Fahrenheit, and Kelvin conversion functions and absolute zero validation.",
    ),
    (
        "feat_03_bookmark_store",
        "Build a small in-memory URL bookmark manager with add, remove, search by tag, and list sorted by title.",
    ),
    (
        "feat_04_markdown_toc",
        "Build a Markdown heading extractor and table-of-contents builder supporting h1-h3 headings with anchor slugs.",
    ),
    (
        "feat_05_wallet_ledger",
        "Build a two-module digital wallet ledger: one module for Transaction/Account models and a second module for deposit, withdraw, and balance calculation.",
    ),
]


def _load_cache() -> dict[str, Any]:
    if STATE_CACHE_PATH.is_file():
        loaded = json.loads(STATE_CACHE_PATH.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return loaded
    return {}


def _save_cache(data: dict[str, Any]) -> None:
    STATE_CACHE_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def run_planner_eval(client: OllamaClient, console: Console) -> list[dict[str, Any]]:
    cfg = LocalCodeConfig(num_ctx=6144, max_fix_retries=3, request_timeout_seconds=120.0)
    rows: list[dict[str, Any]] = []

    for feat_id, prompt_text in FIVE_FEATURE_REQUESTS:
        console.print(f"\n[cyan][Planner Eval] {feat_id}[/cyan]: {prompt_text}")
        scratch = safe_make_workspace(prefix=f"bench6_{feat_id}_")
        t0 = time.monotonic()
        plan_valid = False
        plan_error = ""
        mod_total = 0
        mod_passed = 0
        all_passed = False

        try:
            subprocess.run(["git", "init"], cwd=str(scratch), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Bench"], cwd=str(scratch), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=str(scratch), check=True, capture_output=True)
            init_project(scratch, add_gitignore=True)
            subprocess.run(["git", "add", "."], cwd=str(scratch), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(scratch), check=True, capture_output=True)

            try:
                plan = plan_feature(scratch, prompt_text, client=client, app_config=cfg)
                plan_valid = True
                mod_total = len(plan.modules)
                write_approved_plan(scratch, plan)
                multi = run_all_modules(scratch, client=client, app_config=cfg, run_name=feat_id)
                mod_passed = sum(1 for o in multi.outcomes if o.status == "passing")
                all_passed = multi.all_passed
            except PlanValidationError as exc:
                plan_error = str(exc).splitlines()[0][:140]
        finally:
            safe_rmtree(scratch)

        elapsed = round(time.monotonic() - t0, 2)
        rows.append(
            {
                "feature_id": feat_id,
                "plan_valid": plan_valid,
                "plan_error": plan_error,
                "modules_planned": mod_total,
                "modules_passed": mod_passed,
                "all_passed": all_passed,
                "elapsed": elapsed,
            }
        )
        console.print(
            f"  -> plan_valid={plan_valid} | modules={mod_passed}/{mod_total} | all_passed={all_passed} | time={elapsed}s"
        )
    return rows


def run_reviewer_suite(client: OllamaClient, console: Console, *, reviewer_enabled: bool, runs: int) -> list[dict[str, Any]]:
    cfg = LocalCodeConfig(
        num_ctx=6144,
        max_fix_retries=3,
        request_timeout_seconds=120.0,
        reviewer_enabled=reviewer_enabled,
    )
    orig_specs = sorted(ORIG_SPECS_DIR.glob("*.md"))
    new_specs = sorted(NEW_SPECS_DIR.glob("*.md"))
    label = "rev-on" if reviewer_enabled else "rev-off"

    run_records: list[dict[str, Any]] = []
    for idx in range(1, runs + 1):
        run_id = datetime.now(timezone.utc).strftime(f"{label}-r{idx}-%Y%m%d-%H%M%S")
        console.print(f"\n[cyan]=== Reviewer={reviewer_enabled} Run {idx}/{runs} ({run_id}) ===[/cyan]")
        t0 = time.monotonic()
        orig_rows = _run_suite(client, cfg, orig_specs, "original_10", run_id, console)
        new_rows = _run_suite(client, cfg, new_specs, "new_5", run_id, console)
        elapsed = round(time.monotonic() - t0, 2)
        combined = [*orig_rows, *new_rows]
        run_records.append(
            {
                "run_idx": idx,
                "run_id": run_id,
                "reviewer_enabled": reviewer_enabled,
                "elapsed": elapsed,
                "orig_summary": _summarize(orig_rows),
                "new_summary": _summarize(new_rows),
                "total_summary": _summarize(combined),
                "rows": combined,
            }
        )
    return run_records


def _write_markdown(cache: dict[str, Any], console: Console) -> None:
    lines: list[str] = [
        "# Phase 6 Benchmark Results: Planner & Reviewer",
        "",
        f"- Updated (UTC): {datetime.now(timezone.utc).isoformat()}",
        "- Model: `qwen2.5-coder:7b` (`num_ctx=6144`, `max_fix_retries=3`)",
        "",
        "## Reviewer OFF vs Reviewer ON (15 Specs, 3 Runs Each)",
        "",
        "| Mode | First-Try | Pass After Fixes | Avg Fix Attempts | Avg Time/Module | Failure Categories |",
        "|---|---|---|---:|---:|---|",
    ]

    for key, title in [("reviewer_off", "Reviewer OFF (3 runs)"), ("reviewer_on", "Reviewer ON (3 runs)")]:
        runs = cache.get(key, [])
        if not runs:
            continue
        all_rows = [r for run in runs for r in run["rows"]]
        agg = _summarize(all_rows)
        lines.append(
            f"| **{title}** | "
            f"**{agg['first_try']}/{agg['total']} ({agg['first_try']*100/agg['total']:.1f}%)** | "
            f"**{agg['passed']}/{agg['total']} ({agg['passed']*100/agg['total']:.1f}%)** | "
            f"{agg['avg_retries']:.2f} | {agg['avg_time']:.2f}s | `{agg['categories']}` |"
        )
        for run in runs:
            ts = run["total_summary"]
            lines.append(
                f"| {title} Run {run['run_idx']} | "
                f"{ts['first_try']}/{ts['total']} ({ts['first_try']*100/ts['total']:.1f}%) | "
                f"{ts['passed']}/{ts['total']} ({ts['passed']*100/ts['total']:.1f}%) | "
                f"{ts['avg_retries']:.2f} | {ts['avg_time']:.2f}s | `{ts['categories']}` |"
            )

    planner_rows = cache.get("planner_5", [])
    if planner_rows:
        valid_cnt = sum(1 for r in planner_rows if r["plan_valid"])
        pass_req_cnt = sum(1 for r in planner_rows if r["all_passed"])
        tot_mods = sum(r["modules_planned"] for r in planner_rows)
        pass_mods = sum(r["modules_passed"] for r in planner_rows)
        lines.extend(
            [
                "",
                "## Planner Evaluation (5 Sample Feature Requests)",
                "",
                f"- Plans passing deterministic validator: **{valid_cnt}/{len(planner_rows)}**",
                f"- Feature requests whose generated modules all pass: **{pass_req_cnt}/{len(planner_rows)}** (total modules passed: **{pass_mods}/{tot_mods}**)",
                "",
                "| Feature | Plan Valid | Modules Passed | All Passed | Time (s) | Notes |",
                "|---|---|---:|---|---:|---|",
            ]
        )
        for r in planner_rows:
            note = r["plan_error"].replace("|", "/") if r["plan_error"] else "-"
            lines.append(
                f"| `{r['feature_id']}` | {'yes' if r['plan_valid'] else 'no'} | "
                f"{r['modules_passed']}/{r['modules_planned']} | "
                f"{'yes' if r['all_passed'] else 'no'} | {r['elapsed']:.2f} | {note} |"
            )

    RESULTS_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    console.print(f"\nWrote {RESULTS_PATH}")


def main() -> None:
    cleanup_stale_workspaces(prefixes=("bench6_", "bench_"))
    parser = argparse.ArgumentParser(description="Run Phase 6 Planner & Reviewer benchmarks.")
    parser.add_argument(
        "--mode",
        choices=["all", "planner", "reviewer_off", "reviewer_on"],
        default="all",
        help="Subset to execute (results are merged in phase6_cache.json).",
    )
    parser.add_argument("--runs", type=int, default=3, help="Runs per reviewer mode.")
    args = parser.parse_args()

    console = Console()
    cache = _load_cache()
    config = LocalCodeConfig(num_ctx=6144, max_fix_retries=3, request_timeout_seconds=120.0)

    with OllamaClient(config) as client:
        if args.mode in {"all", "planner"}:
            cache["planner_5"] = run_planner_eval(client, console)
            _save_cache(cache)
            _write_markdown(cache, console)

        if args.mode in {"all", "reviewer_off"}:
            cache["reviewer_off"] = run_reviewer_suite(client, console, reviewer_enabled=False, runs=args.runs)
            _save_cache(cache)
            _write_markdown(cache, console)

        if args.mode in {"all", "reviewer_on"}:
            cache["reviewer_on"] = run_reviewer_suite(client, console, reviewer_enabled=True, runs=args.runs)
            _save_cache(cache)
            _write_markdown(cache, console)


if __name__ == "__main__":
    main()
