"""Run original 10 + new 5 benchmark specs against local Ollama and report results."""

from __future__ import annotations

import argparse
import shutil
import tempfile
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
from localcode.workspace import init_project, parse_module_spec

BENCHMARK_DIR = Path(__file__).resolve().parent
ORIG_SPECS_DIR = BENCHMARK_DIR / "specs"
NEW_SPECS_DIR = BENCHMARK_DIR / "specs_new"
RESULTS_PATH = BENCHMARK_DIR / "results.md"

PHASE5_BASELINE = {
    "first_try_rate": "5/10 (50.0%)",
    "after_fix_rate": "5/10 (50.0%)",
    "avg_retries": "1.50",
    "avg_time": "41.41s",
}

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
        scratch = Path(tempfile.mkdtemp(prefix=f"localcode_{spec.module_id}_"))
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
            shutil.rmtree(scratch, ignore_errors=True)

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

    md_lines: list[str] = [
        "# Benchmark Results",
        "",
        f"- Date (UTC): {datetime.now(timezone.utc).isoformat()}",
        f"- Model: `{config.model}` (`num_ctx={config.num_ctx}`, `max_fix_retries={config.max_fix_retries}`)",
        "",
        "## Comparison vs Phase 5 Baseline (Original 10 Specs)",
        "",
        "| Run | First-try Pass Rate | Pass Rate After Fixes | Avg Fix Attempts | Avg Time/Module | Test Edits | Failure Categories |",
        "|---|---|---|---:|---:|---:|---|",
        (
            f"| Phase 5 Baseline | {PHASE5_BASELINE['first_try_rate']} | "
            f"{PHASE5_BASELINE['after_fix_rate']} | {PHASE5_BASELINE['avg_retries']} | "
            f"{PHASE5_BASELINE['avg_time']} | 0 | `{{'wrong_logic': 5}}` |"
        ),
    ]

    for run in all_runs:
        os_sum = run["orig_summary"]
        ns_sum = run["new_summary"]
        md_lines.append(
            f"| Phase 5c Run {run['run_idx']} (Orig 10) | "
            f"{os_sum['first_try']}/{os_sum['total']} ({os_sum['first_try']*100/os_sum['total']:.1f}%) | "
            f"{os_sum['passed']}/{os_sum['total']} ({os_sum['passed']*100/os_sum['total']:.1f}%) | "
            f"{os_sum['avg_retries']:.2f} | {os_sum['avg_time']:.2f}s | "
            f"{os_sum['test_edits']} | `{os_sum['categories']}` |"
        )
        if ns_sum["total"]:
            md_lines.append(
                f"| Phase 5c Run {run['run_idx']} (New 5 held-out) | "
                f"{ns_sum['first_try']}/{ns_sum['total']} ({ns_sum['first_try']*100/ns_sum['total']:.1f}%) | "
                f"{ns_sum['passed']}/{ns_sum['total']} ({ns_sum['passed']*100/ns_sum['total']:.1f}%) | "
                f"{ns_sum['avg_retries']:.2f} | {ns_sum['avg_time']:.2f}s | "
                f"{ns_sum['test_edits']} | `{ns_sum['categories']}` |"
            )

    for run in all_runs:
        table = Table(title=f"Run {run['run_idx']} Detail ({config.model}, num_ctx={config.num_ctx})")
        table.add_column("Suite")
        table.add_column("Module")
        table.add_column("Result")
        table.add_column("First Try")
        table.add_column("Fix Attempts")
        table.add_column("Test Edited")
        table.add_column("Time (s)")
        table.add_column("Failure Category")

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
            table.add_row(
                r["suite"],
                r["module_id"],
                res_str,
                "yes" if r["first_try"] else "no",
                str(r["retries"]),
                "yes" if r["test_edited"] else "no",
                f"{r['elapsed']:.2f}",
                r["failure_category"],
            )
            note = r["report"].replace("|", "/")[:100]
            md_lines.append(
                f"| {r['suite']} | `{r['module_id']}` | {res_str} | "
                f"{'yes' if r['first_try'] else 'no'} | {r['retries']} | "
                f"{'yes' if r['test_edited'] else 'no'} | {r['elapsed']:.2f} | "
                f"{r['failure_category']} | {note} |"
            )
        console.print(table)

    RESULTS_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    console.print(f"\nWrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
