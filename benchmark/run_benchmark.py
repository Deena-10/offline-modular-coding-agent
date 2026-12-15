"""Run all benchmark module specs against the local Ollama model and write benchmark/results.md."""

from __future__ import annotations

import shutil
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from rich.console import Console
from rich.table import Table

from localcode.config import LocalCodeConfig
from localcode.graph.workflow import run_module
from localcode.llm.client import OllamaClient
from localcode.workspace import init_project, parse_module_spec

BENCHMARK_DIR = Path(__file__).resolve().parent
SPECS_DIR = BENCHMARK_DIR / "specs"
RESULTS_PATH = BENCHMARK_DIR / "results.md"


def _categorize_failure(state: dict) -> str:
    if state.get("status") == "passing":
        return "none"
    report = str(state.get("report", "")).lower()
    test_res = state.get("test_result") or {}
    cat = str(test_res.get("category", ""))

    if "undeclared" in report or "missing dependencies" in report:
        return "bad_imports"
    if "format failed" in report or "apply patch" in report:
        return "malformed_edits"
    if cat == "syntax":
        return "syntax"
    if cat == "environment" or "ollama error" in report:
        return "environment"
    if cat == "timeout":
        return "timeout"
    return "wrong_logic"


def main() -> None:
    console = Console()
    config = LocalCodeConfig(num_ctx=6144, max_fix_retries=3, request_timeout_seconds=120.0)
    spec_paths = sorted(SPECS_DIR.glob("*.md"))
    if not spec_paths:
        console.print(f"[red]No specs found in {SPECS_DIR}[/red]")
        raise SystemExit(1)

    results: list[dict] = []
    run_id = datetime.now(timezone.utc).strftime("bench-%Y%m%d-%H%M%S")

    with OllamaClient(config) as client:
        for spec_path in spec_paths:
            spec = parse_module_spec(spec_path)
            console.print(f"[bold]Running {spec.module_id}[/bold]...")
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
            status = final_state["status"]
            retries = int(final_state["retry_count"])
            first_try = status == "passing" and retries == 0
            fail_cat = _categorize_failure(final_state)

            results.append(
                {
                    "module_id": spec.module_id,
                    "status": status,
                    "first_try": first_try,
                    "retries": retries,
                    "escalated": bool(final_state.get("escalated", False)),
                    "elapsed": elapsed,
                    "failure_category": fail_cat,
                    "report": str(final_state.get("report", "")).splitlines()[0]
                    if final_state.get("report")
                    else "",
                }
            )
            console.print(
                f"  -> {status} | retries={retries} | time={elapsed}s | cat={fail_cat}"
            )

    total = len(results)
    first_try_count = sum(1 for r in results if r["first_try"])
    pass_count = sum(1 for r in results if r["status"] == "passing")
    avg_retries = round(sum(r["retries"] for r in results) / total, 2)
    avg_time = round(sum(r["elapsed"] for r in results) / total, 2)
    total_time = round(sum(r["elapsed"] for r in results), 2)
    cat_counts = Counter(r["failure_category"] for r in results if r["failure_category"] != "none")

    table = Table(title=f"Benchmark Summary ({config.model}, num_ctx={config.num_ctx})")
    table.add_column("Module")
    table.add_column("Status")
    table.add_column("First Try")
    table.add_column("Retries")
    table.add_column("Time (s)")
    table.add_column("Failure Category")
    for r in results:
        table.add_row(
            r["module_id"],
            r["status"],
            "yes" if r["first_try"] else "no",
            str(r["retries"]),
            f"{r['elapsed']:.2f}",
            r["failure_category"],
        )
    console.print(table)
    console.print(
        f"First-try pass rate: {first_try_count}/{total} ({first_try_count * 100 / total:.1f}%)\n"
        f"Pass rate after fixes: {pass_count}/{total} ({pass_count * 100 / total:.1f}%)\n"
        f"Average fix attempts: {avg_retries:.2f}\n"
        f"Average time/module: {avg_time:.2f}s (total: {total_time:.2f}s)\n"
        f"Failure categories: {dict(cat_counts)}"
    )

    md_lines = [
        "# Benchmark Results",
        "",
        f"- Date (UTC): {datetime.now(timezone.utc).isoformat()}",
        f"- Model: `{config.model}` (`num_ctx={config.num_ctx}`, `max_fix_retries={config.max_fix_retries}`)",
        f"- First-try pass rate: **{first_try_count}/{total} ({first_try_count * 100 / total:.1f}%)**",
        f"- Pass rate after fixes: **{pass_count}/{total} ({pass_count * 100 / total:.1f}%)**",
        f"- Average fix attempts: **{avg_retries:.2f}**",
        f"- Average time per module: **{avg_time:.2f}s** (total: {total_time:.2f}s)",
        f"- Failure categories: `{dict(cat_counts)}`",
        "",
        "| Module | Status | First Try | Fix Retries | Escalated | Time (s) | Category | Notes |",
        "|---|---|---|---:|---|---:|---|---|",
    ]
    for r in results:
        note = r["report"].replace("|", "/")[:100]
        md_lines.append(
            f"| `{r['module_id']}` | {r['status']} | {'yes' if r['first_try'] else 'no'} "
            f"| {r['retries']} | {'yes' if r['escalated'] else 'no'} "
            f"| {r['elapsed']:.2f} | {r['failure_category']} | {note} |"
        )
    RESULTS_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    console.print(f"Wrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
