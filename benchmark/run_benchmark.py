"""Run original 10 + new 5 benchmark specs against local Ollama and report results."""

from __future__ import annotations

import argparse
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from localcode.config import LocalCodeConfig
from localcode.graph.workflow import run_module
from localcode.llm.client import OllamaClient
from localcode.test_guard import cleanup_stale_workspaces, safe_make_workspace, safe_rmtree
from localcode.workspace import init_project, parse_module_spec

BENCHMARK_DIR = Path(__file__).resolve().parent
ORIG_SPECS_DIR = BENCHMARK_DIR / "specs"
NEW_SPECS_DIR = BENCHMARK_DIR / "specs_new"
RESULTS_PATH = BENCHMARK_DIR / "results.md"

HISTORICAL_BASELINES = [
    ("Phase 5 Baseline (Orig 10)", "5/10 (50.0%)", "5/10 (50.0%)", "1.50", "41.41s", "0", "`{'wrong_logic': 5}`"),
    ("Phase 5c Run 1 (Orig 10)", "3/10 (30.0%)", "3/10 (30.0%)", "1.70", "68.41s", "1", "`{'bad_code': 4, 'fixer_no_change': 1, 'patch_failed': 2}`"),
    ("Phase 5c Run 2 (Orig 10)", "5/10 (50.0%)", "5/10 (50.0%)", "1.20", "56.17s", "2", "`{'import_error': 2, 'fixer_no_change': 2, 'patch_failed': 1}`"),
    ("Phase 5c Run 1 (New 5)", "3/5 (60.0%)", "3/5 (60.0%)", "1.00", "54.10s", "1", "`{'patch_failed': 1, 'bad_test': 1}`"),
    ("Phase 5c Run 2 (New 5)", "4/5 (80.0%)", "4/5 (80.0%)", "0.60", "40.41s", "0", "`{'bad_test': 1}`"),
]

VALID_FAILURE_CATEGORIES = (
    "bad_test",
    "bad_code",
    "patch_failed",
    "fixer_no_change",
    "import_error",
    "timeout",
)


def _categorize_failure(state: dict[str, Any]) -> str:
    if state.get("status") == "passing":
        return "none"
    reason = str(state.get("last_failure_reason", "")).strip()
    if reason in VALID_FAILURE_CATEGORIES:
        return reason

    report = str(state.get("report", "")).lower()
    test_res = state.get("test_result") or {}
    cat = str(test_res.get("category", ""))

    if cat == "timeout":
        return "timeout"
    if "no-op" in report or "identical" in report:
        return "fixer_no_change"
    if "format failed" in report or "apply patch" in report or "patch rejected" in report:
        return "patch_failed"
    if cat == "syntax" or "undeclared" in report or "missing dependencies" in report:
        return "import_error"
    return "bad_code"


def _run_suite(
    client: OllamaClient,
    config: LocalCodeConfig,
    spec_paths: list[Path],
    suite_name: str,
    run_id: str,
    console: Console,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for spec_path in spec_paths:
        spec = parse_module_spec(spec_path)
        console.print(f"[bold][{suite_name}] Running {spec.module_id}[/bold]...")
        scratch = safe_make_workspace(prefix=f"bench_{spec.module_id}_")
        t0 = time.monotonic()
        try:
            init_project(scratch, add_gitignore=False)
            final_state = run_module(
                scratch,
                spec,
                client=client,
                app_config=config,
                run_name=run_id,
            )
        finally:
            safe_rmtree(scratch)

        elapsed = round(time.monotonic() - t0, 2)
        status = str(final_state["status"])
        retries = int(final_state["retry_count"])
        first_try = status == "passing" and retries == 0
        test_edited = bool(final_state.get("test_edited", False))
        fail_cat = _categorize_failure(final_state)

        rows.append(
            {
                "suite": suite_name,
                "module_id": spec.module_id,
                "passed": status == "passing",
                "status": status,
                "first_try": first_try,
                "retries": retries,
                "test_edited": test_edited,
                "escalated": bool(final_state.get("escalated", False)),
                "elapsed": elapsed,
                "failure_category": fail_cat,
                "report": str(final_state.get("report", "")).splitlines()[0]
                if final_state.get("report")
                else "",
            }
        )
        console.print(
            f"  -> {status} | retries={retries} | test_edited={test_edited} | "
            f"time={elapsed}s | cat={fail_cat}"
        )
    return rows


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    first_try = sum(1 for r in rows if r["first_try"])
    passed = sum(1 for r in rows if r["passed"])
    test_edits = sum(1 for r in rows if r["test_edited"])
    avg_retries = round(sum(r["retries"] for r in rows) / total, 2) if total else 0.0
    avg_time = round(sum(r["elapsed"] for r in rows) / total, 2) if total else 0.0
    total_time = round(sum(r["elapsed"] for r in rows), 2)
    cats = Counter(r["failure_category"] for r in rows if r["failure_category"] != "none")
    return {
        "total": total,
        "first_try": first_try,
        "passed": passed,
        "test_edits": test_edits,
        "avg_retries": avg_retries,
        "avg_time": avg_time,
        "total_time": total_time,
        "categories": dict(cats),
    }


def main() -> None:
    cleanup_stale_workspaces(prefixes=("bench_",))
    parser = argparse.ArgumentParser(description="Run localcode benchmark suites.")
    parser.add_argument("--runs", type=int, default=1, help="Number of full benchmark runs to execute.")
    args = parser.parse_args()

    console = Console()
    config = LocalCodeConfig(num_ctx=6144, max_fix_retries=3, request_timeout_seconds=120.0)
    orig_specs = sorted(ORIG_SPECS_DIR.glob("*.md"))
    new_specs = sorted(NEW_SPECS_DIR.glob("*.md"))

    all_runs: list[dict[str, Any]] = []
    with OllamaClient(config) as client:
        for run_idx in range(1, args.runs + 1):
            run_id = datetime.now(timezone.utc).strftime(f"bench-r{run_idx}-%Y%m%d-%H%M%S")
            console.print(f"\n[cyan]=== Benchmark Run {run_idx}/{args.runs} ({run_id}) ===[/cyan]")
            orig_rows = _run_suite(client, config, orig_specs, "original_10", run_id, console)
            new_rows = _run_suite(client, config, new_specs, "new_5", run_id, console)
            combined = [*orig_rows, *new_rows]
            all_runs.append(
                {
                    "run_idx": run_idx,
                    "run_id": run_id,
                    "orig_rows": orig_rows,
                    "new_rows": new_rows,
                    "orig_summary": _summarize(orig_rows),
                    "new_summary": _summarize(new_rows),
                    "total_summary": _summarize(combined),
                }
            )

    # Aggregate averages and per-module pass counts across runs
    n_runs = len(all_runs)
    orig_agg = _summarize([r for run in all_runs for r in run["orig_rows"]])
    new_agg = _summarize([r for run in all_runs for r in run["new_rows"]])
    comb_agg = _summarize([r for run in all_runs for r in (*run["orig_rows"], *run["new_rows"])])

    per_module_rows: dict[str, list[dict[str, Any]]] = {}
    for run in all_runs:
        for r in [*run["orig_rows"], *run["new_rows"]]:
            per_module_rows.setdefault(r["module_id"], []).append(r)

    md_lines: list[str] = [
        "# Benchmark Results",
        "",
        f"- Date (UTC): {datetime.now(timezone.utc).isoformat()}",
        f"- Model: `{config.model}` (`num_ctx={config.num_ctx}`, `max_fix_retries={config.max_fix_retries}`, `temperature_retry={config.temperature_retry}`)",
        f"- Runs executed: **{n_runs}**",
        "",
        "## Phase 5d Averages Across Runs vs Historical Baselines",
        "",
        "| Run / Summary | First-try Pass Rate | Pass Rate After Fixes | Avg Fix Attempts | Avg Time/Module | Test Edits | Failure Categories |",
        "|---|---|---|---:|---:|---:|---|",
    ]
    for label, ft, af, ar, at, te, fc in HISTORICAL_BASELINES:
        md_lines.append(f"| {label} | {ft} | {af} | {ar} | {at} | {te} | {fc} |")

    md_lines.append(
        f"| **Phase 5d Avg ({n_runs} runs, Orig 10)** | "
        f"**{orig_agg['first_try']}/{orig_agg['total']} ({orig_agg['first_try']*100/orig_agg['total']:.1f}%)** | "
        f"**{orig_agg['passed']}/{orig_agg['total']} ({orig_agg['passed']*100/orig_agg['total']:.1f}%)** | "
        f"{orig_agg['avg_retries']:.2f} | {orig_agg['avg_time']:.2f}s | {orig_agg['test_edits']} | `{orig_agg['categories']}` |"
    )
    if new_agg["total"]:
        md_lines.append(
            f"| **Phase 5d Avg ({n_runs} runs, New 5)** | "
            f"**{new_agg['first_try']}/{new_agg['total']} ({new_agg['first_try']*100/new_agg['total']:.1f}%)** | "
            f"**{new_agg['passed']}/{new_agg['total']} ({new_agg['passed']*100/new_agg['total']:.1f}%)** | "
            f"{new_agg['avg_retries']:.2f} | {new_agg['avg_time']:.2f}s | {new_agg['test_edits']} | `{new_agg['categories']}` |"
        )
    md_lines.append(
        f"| **Phase 5d Avg ({n_runs} runs, All 15)** | "
        f"**{comb_agg['first_try']}/{comb_agg['total']} ({comb_agg['first_try']*100/comb_agg['total']:.1f}%)** | "
        f"**{comb_agg['passed']}/{comb_agg['total']} ({comb_agg['passed']*100/comb_agg['total']:.1f}%)** | "
        f"{comb_agg['avg_retries']:.2f} | {comb_agg['avg_time']:.2f}s | {comb_agg['test_edits']} | `{comb_agg['categories']}` |"
    )

    for run in all_runs:
        os_sum = run["orig_summary"]
        ns_sum = run["new_summary"]
        md_lines.append(
            f"| Phase 5d Run {run['run_idx']} (Orig 10) | "
            f"{os_sum['first_try']}/{os_sum['total']} ({os_sum['first_try']*100/os_sum['total']:.1f}%) | "
            f"{os_sum['passed']}/{os_sum['total']} ({os_sum['passed']*100/os_sum['total']:.1f}%) | "
            f"{os_sum['avg_retries']:.2f} | {os_sum['avg_time']:.2f}s | "
            f"{os_sum['test_edits']} | `{os_sum['categories']}` |"
        )
        if ns_sum["total"]:
            md_lines.append(
                f"| Phase 5d Run {run['run_idx']} (New 5) | "
                f"{ns_sum['first_try']}/{ns_sum['total']} ({ns_sum['first_try']*100/ns_sum['total']:.1f}%) | "
                f"{ns_sum['passed']}/{ns_sum['total']} ({ns_sum['passed']*100/ns_sum['total']:.1f}%) | "
                f"{ns_sum['avg_retries']:.2f} | {ns_sum['avg_time']:.2f}s | "
                f"{ns_sum['test_edits']} | `{ns_sum['categories']}` |"
            )

    # Per-module pass count summary table
    agg_table = Table(title=f"Per-Module Summary Across {n_runs} Runs ({config.model}, num_ctx={config.num_ctx})")
    agg_table.add_column("Suite")
    agg_table.add_column("Module")
    agg_table.add_column("Pass Count")
    agg_table.add_column("First-Try Count")
    agg_table.add_column("Test Edits")
    agg_table.add_column("Avg Retries")
    agg_table.add_column("Categories")

    md_lines.extend(
        [
            "",
            f"## Per-Module Pass Counts Across {n_runs} Runs",
            "",
            "| Suite | Module | Pass Count | First-Try Count | Test Edits | Avg Retries | Avg Time (s) | Categories |",
            "|---|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for mod_id, items in per_module_rows.items():
        suite = items[0]["suite"]
        pass_cnt = sum(1 for x in items if x["passed"])
        ft_cnt = sum(1 for x in items if x["first_try"])
        te_cnt = sum(1 for x in items if x["test_edited"])
        avg_r = round(sum(x["retries"] for x in items) / len(items), 2)
        avg_t = round(sum(x["elapsed"] for x in items) / len(items), 2)
        cats = dict(Counter(x["failure_category"] for x in items if x["failure_category"] != "none"))
        agg_table.add_row(
            suite,
            mod_id,
            f"{pass_cnt}/{len(items)}",
            f"{ft_cnt}/{len(items)}",
            str(te_cnt),
            f"{avg_r:.2f}",
            str(cats),
        )
        md_lines.append(
            f"| {suite} | `{mod_id}` | {pass_cnt}/{len(items)} | {ft_cnt}/{len(items)} | "
            f"{te_cnt} | {avg_r:.2f} | {avg_t:.2f} | `{cats}` |"
        )

    console.print(agg_table)
    console.print(
        f"Orig 10 Avg Pass Rate: {orig_agg['passed']}/{orig_agg['total']} ({orig_agg['passed']*100/orig_agg['total']:.1f}%)\n"
        f"New 5 Avg Pass Rate: {new_agg['passed']}/{new_agg['total']} ({new_agg['passed']*100/new_agg['total']:.1f}%)\n"
        f"All 15 Avg Pass Rate: {comb_agg['passed']}/{comb_agg['total']} ({comb_agg['passed']*100/comb_agg['total']:.1f}%)"
    )

    for run in all_runs:
        md_lines.extend(
            [
                "",
                f"## Run {run['run_idx']} Per-Module Details (`{run['run_id']}`)",
                "",
                "| Suite | Module | Result | First Try | Fix Attempts | Test Edited | Time (s) | Category | Notes |",
                "|---|---|---|---|---:|---|---:|---|---|",
            ]
        )
        for r in [*run["orig_rows"], *run["new_rows"]]:
            res_str = "PASS" if r["passed"] else "FAIL"
            note = r["report"].replace("|", "/")[:100]
            md_lines.append(
                f"| {r['suite']} | `{r['module_id']}` | {res_str} | "
                f"{'yes' if r['first_try'] else 'no'} | {r['retries']} | "
                f"{'yes' if r['test_edited'] else 'no'} | {r['elapsed']:.2f} | "
                f"{r['failure_category']} | {note} |"
            )

    RESULTS_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    console.print(f"\nWrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
