"""Run multi-language benchmarks (Go, Java, JS/TS, React, Rust) in Docker sandbox and append to benchmark/results_languages.md."""

from __future__ import annotations

import argparse
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console

from localcode.config import LocalCodeConfig
from localcode.graph.workflow import run_module
from localcode.llm.client import OllamaClient
from localcode.sandbox import build_sandbox_image, remove_labeled_sandbox_image
from localcode.test_guard import cleanup_stale_workspaces, safe_make_workspace, safe_rmtree
from localcode.workspace import init_project, parse_module_spec

BENCHMARK_DIR = Path(__file__).resolve().parent
RESULTS_PATH = BENCHMARK_DIR / "results_languages.md"


def _init_language_workspace(ws: Path, language: str) -> None:
    init_project(ws, add_gitignore=True, default_sandbox="docker")
    if language == "go":
        (ws / "go.mod").write_text(
            "module example.com/bench\n\ngo 1.23\n\nrequire github.com/google/uuid v1.6.0\n",
            encoding="utf-8",
        )
        (ws / "go.sum").write_text(
            "github.com/google/uuid v1.6.0 h1:NIvaJDMOsjHA8n1jAhLSgzrAzy1Hgr+hNrb57e+94F0=\n"
            "github.com/google/uuid v1.6.0/go.mod h1:TIyPZe4MgqvfeYDBFedMoGGpEw/LqOeaOT+nhxU+yHo=\n",
            encoding="utf-8",
        )
    elif language == "java":
        (ws / "pom.xml").write_text(
            """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.bench</groupId>
  <artifactId>bench</artifactId>
  <version>1.0.0</version>
  <properties>
    <maven.compiler.source>22</maven.compiler.source>
    <maven.compiler.target>22</maven.compiler.target>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.apache.commons</groupId>
      <artifactId>commons-lang3</artifactId>
      <version>3.17.0</version>
    </dependency>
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
    elif language == "javascript":
        import json as _json

        (ws / "package.json").write_text(
            _json.dumps(
                {
                    "name": "js-bench",
                    "version": "1.0.0",
                    "type": "module",
                    "scripts": {"test": "vitest run"},
                    "dependencies": {"zod": "^3.23.8"},
                    "devDependencies": {"vitest": "^2.1.0", "typescript": "^5.7.0"},
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (ws / "tsconfig.json").write_text(
            _json.dumps(
                {
                    "compilerOptions": {
                        "target": "ES2022",
                        "module": "ESNext",
                        "moduleResolution": "Bundler",
                        "strict": True,
                        "skipLibCheck": True,
                        "noEmit": True,
                    },
                    "include": ["src/**/*", "tests/**/*"],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    elif language == "react":
        import json as _json

        (ws / "package.json").write_text(
            _json.dumps(
                {
                    "name": "react-bench",
                    "version": "1.0.0",
                    "type": "module",
                    "scripts": {"test": "vitest run --environment jsdom"},
                    "dependencies": {"react": "^18.3.1", "react-dom": "^18.3.1", "clsx": "^2.1.1"},
                    "devDependencies": {
                        "vitest": "^2.1.0",
                        "typescript": "^5.7.0",
                        "@types/react": "^18.3.0",
                        "@types/react-dom": "^18.3.0",
                        "@testing-library/react": "^16.0.0",
                        "jsdom": "^25.0.0",
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (ws / "tsconfig.json").write_text(
            _json.dumps(
                {
                    "compilerOptions": {
                        "target": "ES2022",
                        "module": "ESNext",
                        "moduleResolution": "Bundler",
                        "jsx": "react-jsx",
                        "strict": True,
                        "skipLibCheck": True,
                        "noEmit": True,
                    },
                    "include": ["src/**/*", "tests/**/*"],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    elif language == "rust":
        (ws / "Cargo.toml").write_text(
            '[package]\nname = "bench_crate"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nitoa = "1.0"\n',
            encoding="utf-8",
        )


def _image_size_mb(image_name: str) -> str:
    try:
        out = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Size}}", image_name],
            text=True,
        ).strip()
        return f"{int(out) / (1024**2):.1f} MB"
    except Exception:
        return "unknown"


def _run_one_spec(
    client: OllamaClient,
    config: LocalCodeConfig,
    spec_path: Path,
    run_id: str,
    ws: Path,
    console: Console,
) -> dict[str, Any]:
    spec = parse_module_spec(spec_path)
    console.print(f"[bold][{config.language}] Running {spec.module_id}[/bold]...")
    t0 = time.monotonic()
    state = run_module(
        ws,
        spec,
        client=client,
        app_config=config,
        run_name=f"{run_id}-{spec.module_id}",
    )
    elapsed = round(time.monotonic() - t0, 2)
    passed = state.get("status") == "passing"
    retries = int(state.get("retry_count", 0))
    cat = "none" if passed else str(state.get("last_failure_reason") or (state.get("test_result") or {}).get("category") or "bad_code")
    console.print(f"  -> {state.get('status')} | retries={retries} | time={elapsed}s | cat={cat}")
    return {
        "module_id": spec.module_id,
        "passed": passed,
        "retries": retries,
        "elapsed": elapsed,
        "category": cat,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run language benchmark (5 specs + 3-module chain).")
    parser.add_argument("--language", required=True, choices=["go", "java", "javascript", "react", "rust"])
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    cleanup_stale_workspaces(prefixes=(f"bench_{args.language}_",))
    console = Console()
    from localcode.adapters import get_adapter

    adapter = get_adapter(args.language)
    cfg = LocalCodeConfig(
        language=args.language,
        sandbox="docker",
        source_dirs=list(adapter.default_source_dirs),
        test_dirs=list(adapter.default_test_dirs),
        num_ctx=6144,
        max_fix_retries=3,
        request_timeout_seconds=120.0,
    )

    specs_dir = BENCHMARK_DIR / f"specs_{args.language}"
    chain_dir = BENCHMARK_DIR / f"specs_{args.language}_chain"
    unit_specs = sorted(specs_dir.glob("*.md"))
    chain_specs = sorted(chain_dir.glob("*.md"))

    # Build one reusable scratch project image for this benchmark to measure size and verify offline deps
    unit_rows: list[dict[str, Any]] = []
    chain_rows: list[dict[str, Any]] = []
    base_size = "unknown"
    proj_size = "unknown"

    with OllamaClient(cfg) as client:
        for run_idx in range(1, args.runs + 1):
            run_id = datetime.now(timezone.utc).strftime(f"{args.language}-r{run_idx}-%H%M%S")
            # Standalone specs (each in isolated workspace)
            for sp in unit_specs:
                ws = safe_make_workspace(prefix=f"bench_{args.language}_u_")
                img = ""
                try:
                    _init_language_workspace(ws, args.language)
                    bres = build_sandbox_image(ws, cfg)
                    img = bres.image_name
                    if proj_size == "unknown":
                        from localcode.adapters import get_adapter
                        base_size = _image_size_mb(get_adapter(args.language).base_image_name)
                        proj_size = _image_size_mb(img)
                    unit_rows.append(_run_one_spec(client, cfg, sp, run_id, ws, console))
                finally:
                    if img:
                        remove_labeled_sandbox_image(img)
                    safe_rmtree(ws)

            # 3-module chain (shared workspace across the 3 modules)
            ws_c = safe_make_workspace(prefix=f"bench_{args.language}_c_")
            img_c = ""
            try:
                _init_language_workspace(ws_c, args.language)
                bres_c = build_sandbox_image(ws_c, cfg)
                img_c = bres_c.image_name
                chain_broken = False
                for sp in chain_specs:
                    if chain_broken:
                        spec = parse_module_spec(sp)
                        chain_rows.append(
                            {
                                "module_id": spec.module_id,
                                "passed": False,
                                "retries": 0,
                                "elapsed": 0.0,
                                "category": "blocked_by_dep",
                            }
                        )
                        continue
                    row = _run_one_spec(client, cfg, sp, run_id, ws_c, console)
                    chain_rows.append(row)
                    if not row["passed"]:
                        chain_broken = True
            finally:
                if img_c:
                    remove_labeled_sandbox_image(img_c)
                safe_rmtree(ws_c)

    all_rows = [*unit_rows, *chain_rows]
    passed = sum(1 for r in all_rows if r["passed"])
    total = len(all_rows)
    pct = (passed * 100.0 / total) if total else 0.0
    avg_t = round(sum(r["elapsed"] for r in all_rows) / total, 2) if total else 0.0
    cats = dict(Counter(r["category"] for r in all_rows if r["category"] != "none"))
    rating = "supported" if pct >= 50.0 else "experimental"

    unit_p = sum(1 for r in unit_rows if r["passed"])
    chain_p = sum(1 for r in chain_rows if r["passed"])
    summary = (
        f"\n## {args.language.upper()} Benchmark ({args.runs} runs, Docker sandbox)\n"
        f"- Date (UTC): {datetime.now(timezone.utc).isoformat()}\n"
        f"- Rating: **{rating}** ({passed}/{total} = {pct:.1f}%)\n"
        f"- Standalone+Backend (5 specs x {args.runs}): **{unit_p}/{len(unit_rows)}**\n"
        f"- 3-Module Chain (3 specs x {args.runs}): **{chain_p}/{len(chain_rows)}**\n"
        f"- Avg Time/Module: **{avg_t:.2f}s**\n"
        f"- Failure Categories: `{cats}`\n"
        f"- Image Sizes: base=`{base_size}`, project=`{proj_size}`\n"
    )
    console.print(summary)

    prev = RESULTS_PATH.read_text(encoding="utf-8") if RESULTS_PATH.is_file() else "# Multi-Language Benchmark Results\n"
    RESULTS_PATH.write_text(prev + summary, encoding="utf-8")


if __name__ == "__main__":
    main()
