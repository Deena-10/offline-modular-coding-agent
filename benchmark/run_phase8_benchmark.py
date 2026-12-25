"""Phase 8 benchmark runner: 3-spec cross-module chain (3 runs) + 15-spec regression check (1 run)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from localcode.config import LocalCodeConfig
from localcode.llm.client import OllamaClient
from localcode.runner import run_all_modules
from localcode.sandbox import build_sandbox_image, default_docker_image_name
from localcode.test_guard import (
    cleanup_docker_artifacts,
    cleanup_stale_workspaces,
    safe_make_workspace,
    safe_rmtree,
)
from localcode.workspace import init_project

from run_benchmark import NEW_SPECS_DIR, ORIG_SPECS_DIR, _run_suite, _summarize

BENCHMARK_DIR = Path(__file__).resolve().parent
CHAIN_SPECS_DIR = BENCHMARK_DIR / "specs_chain"
PHASE8_RESULTS_PATH = BENCHMARK_DIR / "results_phase8.md"

# Phase 5d per-module pass counts across 3 runs (recorded in benchmark/results.md)
PHASE5D_PASS_COUNTS: dict[str, str] = {
    "01_email_validator": "3/3",
    "02_task_model": "3/3",
    "03_slugify_util": "3/3",
    "04_memory_repo": "3/3",
    "05_cli_kv_parser": "2/3",
    "06_json_file_store": "0/3",
    "07_rate_limiter": "3/3",
    "08_csv_summary": "0/3",
    "09_retry_backoff": "0/3",
    "10_invoice_calc": "1/3",
    "11_ini_config_parser": "3/3",
    "12_semver_compare": "2/3",
    "13_lru_cache_store": "2/3",
    "14_matrix_ops": "2/3",
    "15_event_bus": "3/3",
}


def _run_chain_once(
    client: OllamaClient,
    config: LocalCodeConfig,
    chain_specs: list[Path],
    run_id: str,
    console: Console,
) -> dict[str, Any]:
    scratch = safe_make_workspace(prefix="bench8_chain_")
    t0 = time.monotonic()
    built_image = ""
    try:
        subprocess.run(["git", "init"], cwd=str(scratch), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Bench"], cwd=str(scratch), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "bench@example.com"], cwd=str(scratch), check=True, capture_output=True)
        init_project(scratch, add_gitignore=True)
        modules_dir = scratch / ".agent" / "modules"
        for spec_file in chain_specs:
            shutil.copy2(spec_file, modules_dir / spec_file.name)
        subprocess.run(["git", "add", "."], cwd=str(scratch), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "bench init"], cwd=str(scratch), check=True, capture_output=True)

        run_cfg = config
        if config.sandbox == "docker":
            img = default_docker_image_name(scratch)
            run_cfg = config.model_copy(update={"docker_image": img})
            build_sandbox_image(scratch, run_cfg)
            built_image = img

        multi = run_all_modules(
            scratch,
            client=client,
            app_config=run_cfg,
            run_name=run_id,
            event_callback=console.print,
        )
    finally:
        cleanup_docker_artifacts(
            image_names=[built_image] if built_image else (),
            image_prefixes=("localcode-bench8-chain-",),
        )
        safe_rmtree(scratch)

    elapsed = round(time.monotonic() - t0, 2)
    rows = []
    for o in multi.outcomes:
        rows.append(
            {
                "module_id": o.module_id,
                "status": o.status,
                "passed": o.status == "passing",
                "retries": o.retry_count,
                "blocked_by": o.blocked_by,
                "report": o.report.splitlines()[0] if o.report else "",
            }
        )
    return {
        "run_id": run_id,
        "all_passed": multi.all_passed,
        "elapsed": elapsed,
        "rows": rows,
    }


def main() -> None:
    cleanup_stale_workspaces(prefixes=("bench8_", "bench_"))
    cleanup_docker_artifacts(image_prefixes=("localcode-bench8-chain-",))
    parser = argparse.ArgumentParser(description="Run Phase 8 chained & regression benchmarks.")
    parser.add_argument("--chain-runs", type=int, default=3, help="Number of times to run the 3-spec chain.")
    parser.add_argument("--skip-regression", action="store_true", help="Skip the 15-spec regression run.")
    parser.add_argument("--sandbox", choices=["none", "docker"], default="none", help="Test sandbox mode.")
    parser.add_argument("--results-file", type=Path, default=PHASE8_RESULTS_PATH, help="Markdown output path.")
    args = parser.parse_args()

    console = Console()
    config = LocalCodeConfig(
        num_ctx=6144,
        max_fix_retries=3,
        request_timeout_seconds=120.0,
        sandbox=args.sandbox,
    )
    chain_specs = sorted(CHAIN_SPECS_DIR.glob("*.md"))

    chain_runs: list[dict[str, Any]] = []
    regression_orig: list[dict[str, Any]] = []
    regression_new: list[dict[str, Any]] = []

    with OllamaClient(config) as client:
        for idx in range(1, args.chain_runs + 1):
            run_id = datetime.now(timezone.utc).strftime(f"chain-r{idx}-%Y%m%d-%H%M%S")
            console.print(f"\n[cyan]=== Chain Run {idx}/{args.chain_runs} ({run_id}) ===[/cyan]")
            res = _run_chain_once(client, config, chain_specs, run_id, console)
            chain_runs.append({"run_idx": idx, **res})
            passed_cnt = sum(1 for r in res["rows"] if r["passed"])
            console.print(
                f"Chain Run {idx}: {passed_cnt}/{len(res['rows'])} modules passed "
                f"(all_passed={res['all_passed']}, time={res['elapsed']}s)"
            )

        if not args.skip_regression:
            reg_id = datetime.now(timezone.utc).strftime("p8-reg-%Y%m%d-%H%M%S")
            console.print(f"\n[cyan]=== 15-Spec Regression Check ({reg_id}) ===[/cyan]")
            orig_specs = sorted(ORIG_SPECS_DIR.glob("*.md"))
            new_specs = sorted(NEW_SPECS_DIR.glob("*.md"))
            regression_orig = _run_suite(client, config, orig_specs, "original_10", reg_id, console)
            regression_new = _run_suite(client, config, new_specs, "new_5", reg_id, console)

    # Chain summary
    chain_table = Table(title=f"3-Spec Chain Benchmark ({args.chain_runs} runs)")
    chain_table.add_column("Module")
    chain_table.add_column("Pass Count")
    chain_table.add_column("Blocked Count")
    chain_table.add_column("Statuses")

    per_chain_mod: dict[str, list[dict[str, Any]]] = {}
    for cr in chain_runs:
        for row in cr["rows"]:
            per_chain_mod.setdefault(row["module_id"], []).append(row)

    md: list[str] = [
        "# Phase 8 Benchmark Results",
        "",
        f"- Date (UTC): {datetime.now(timezone.utc).isoformat()}",
        f"- Model: `{config.model}` (`num_ctx={config.num_ctx}`, `max_fix_retries={config.max_fix_retries}`)",
        "",
        f"## 3-Module Cross-Module Chain ({args.chain_runs} runs)",
        "",
        "| Module | Pass Count | Blocked Count | Run Outcomes |",
        "|---|---:|---:|---|",
    ]

    full_chain_passes = sum(1 for cr in chain_runs if cr["all_passed"])
    for mod_id, items in per_chain_mod.items():
        passes = sum(1 for x in items if x["passed"])
        blocked = sum(1 for x in items if x["status"] == "blocked")
        statuses = ", ".join(
            f"r{i+1}:{x['status']}(r={x['retries']})" for i, x in enumerate(items)
        )
        chain_table.add_row(mod_id, f"{passes}/{len(items)}", str(blocked), statuses)
        md.append(f"| `{mod_id}` | {passes}/{len(items)} | {blocked} | {statuses} |")

    md.append("")
    md.append(f"- Full-chain passes (3/3 modules passed): **{full_chain_passes}/{args.chain_runs}**")
    total_chain_mods = sum(len(cr["rows"]) for cr in chain_runs)
    total_chain_mod_passes = sum(1 for cr in chain_runs for r in cr["rows"] if r["passed"])
    avg_chain_elapsed = round(sum(cr["elapsed"] for cr in chain_runs) / len(chain_runs), 2) if chain_runs else 0.0
    avg_mod_elapsed = round(sum(cr["elapsed"] for cr in chain_runs) / total_chain_mods, 2) if total_chain_mods else 0.0
    md.append(f"- Total chain module passes: **{total_chain_mod_passes}/{total_chain_mods}**")
    md.append(f"- Sandbox mode: `{config.sandbox}` | Avg chain elapsed: **{avg_chain_elapsed}s** | Avg per module: **{avg_mod_elapsed}s**")
    console.print(chain_table)
    console.print(
        f"Full-chain passes: {full_chain_passes}/{args.chain_runs} | "
        f"Total module passes: {total_chain_mod_passes}/{total_chain_mods} | "
        f"Avg chain={avg_chain_elapsed}s, Avg/module={avg_mod_elapsed}s"
    )

    if regression_orig or regression_new:
        combined = [*regression_orig, *regression_new]
        orig_s = _summarize(regression_orig)
        new_s = _summarize(regression_new)
        all_s = _summarize(combined)

        md.extend(
            [
                "",
                "## 15-Spec Regression Check vs Phase 5d Baseline",
                "",
                f"- Original 10: **{orig_s['passed']}/{orig_s['total']}** (first-try {orig_s['first_try']}/{orig_s['total']}, avg retries {orig_s['avg_retries']:.2f}, avg time {orig_s['avg_time']:.2f}s) vs Phase 5d avg 18/30 (60.0%)",
                f"- New 5: **{new_s['passed']}/{new_s['total']}** (first-try {new_s['first_try']}/{new_s['total']}, avg retries {new_s['avg_retries']:.2f}, avg time {new_s['avg_time']:.2f}s) vs Phase 5d avg 12/15 (80.0%)",
                f"- All 15: **{all_s['passed']}/{all_s['total']}** (first-try {all_s['first_try']}/{all_s['total']}, avg retries {all_s['avg_retries']:.2f}, avg time {all_s['avg_time']:.2f}s) vs Phase 5d avg 30/45 (66.7%)",
                "",
                "| Suite | Module | Phase 8 Result | Retries | Time (s) | Category | Phase 5d Count | Delta vs Phase 5d |",
                "|---|---|---|---:|---:|---|---|---|",
            ]
        )

        worse: list[str] = []
        reg_table = Table(title="15-Spec Regression Check")
        reg_table.add_column("Module")
        reg_table.add_column("Result")
        reg_table.add_column("Retries", justify="right")
        reg_table.add_column("Phase 5d")
        reg_table.add_column("Comparison")

        for row in combined:
            mod_id = row["module_id"]
            p5d = PHASE5D_PASS_COUNTS.get(mod_id, "?")
            p5d_num = int(p5d.split("/")[0]) if "/" in p5d else 0
            passed = bool(row["passed"])
            if not passed and p5d_num == 3:
                comp = "WORSE (was 3/3)"
                worse.append(f"{mod_id} (PASS 3/3 in Phase 5d -> FAIL now: {row['failure_category']})")
            elif not passed and p5d_num >= 2:
                comp = f"WORSE (was {p5d})"
                worse.append(f"{mod_id} ({p5d} in Phase 5d -> FAIL now: {row['failure_category']})")
            elif passed and p5d_num == 0:
                comp = "BETTER (was 0/3)"
            else:
                comp = "SAME/OK"

            res_str = "PASS" if passed else "FAIL"
            reg_table.add_row(mod_id, res_str, str(row["retries"]), p5d, comp)
            md.append(
                f"| {row['suite']} | `{mod_id}` | {res_str} | {row['retries']} | "
                f"{row['elapsed']:.2f} | {row['failure_category']} | {p5d} | {comp} |"
            )

        console.print(reg_table)
        md.append("")
        md.append(f"- Modules that got worse vs Phase 5d: {', '.join(worse) if worse else 'none'}")
        console.print(f"All 15 regression: {all_s['passed']}/{all_s['total']}")
        console.print(f"Worse vs Phase 5d: {', '.join(worse) if worse else 'none'}")

    args.results_file.write_text("\n".join(md) + "\n", encoding="utf-8")
    console.print(f"\nWrote {args.results_file}")


if __name__ == "__main__":
    main()
