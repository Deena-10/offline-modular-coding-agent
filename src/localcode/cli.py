"""Typer CLI entrypoint for localcode."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.table import Table

from localcode import __version__
from localcode.config import LocalCodeConfig, load_config
from localcode.git_ops import GitError
from localcode.graph.workflow import run_module
from localcode.llm.client import OllamaClient, OllamaError, RunningModelInfo
from localcode.workspace import (
    ModuleSpecError,
    find_module_spec,
    init_project,
    parse_module_spec,
)

app = typer.Typer(
    name="localcode",
    help="Local, offline modular coding agent powered by Ollama.",
    no_args_is_help=True,
)
console = Console()

REQUIRED_OLLAMA_ENV: dict[str, str] = {
    "OLLAMA_FLASH_ATTENTION": "1",
    "OLLAMA_KV_CACHE_TYPE": "q8_0",
}


class _StructuredProbe(BaseModel):
    """Trivial schema used to verify Ollama structured JSON output."""

    status: str
    ok: bool


@dataclass(frozen=True)
class EnvCheckResult:
    """Result of checking one Ollama environment variable."""

    name: str
    expected: str
    process_value: str | None
    user_value: str | None
    passed: bool
    detail: str


def _read_windows_user_env(name: str) -> str | None:
    """Read a Windows User environment variable from HKCU\\Environment."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value)
    except OSError:
        return None


def inspect_ollama_env(
    environ: dict[str, str] | None = None,
    user_env_reader: Any | None = None,
) -> list[EnvCheckResult]:
    """Check OLLAMA_FLASH_ATTENTION and OLLAMA_KV_CACHE_TYPE in process and Windows User env."""
    env = environ if environ is not None else dict(os.environ)
    read_user = user_env_reader if user_env_reader is not None else _read_windows_user_env
    results: list[EnvCheckResult] = []

    for name, expected in REQUIRED_OLLAMA_ENV.items():
        proc_val = env.get(name)
        user_val = read_user(name)

        if proc_val == expected:
            results.append(
                EnvCheckResult(
                    name=name,
                    expected=expected,
                    process_value=proc_val,
                    user_value=user_val,
                    passed=True,
                    detail=f"process env = {proc_val!r}",
                )
            )
        elif proc_val is not None:
            results.append(
                EnvCheckResult(
                    name=name,
                    expected=expected,
                    process_value=proc_val,
                    user_value=user_val,
                    passed=False,
                    detail=f"process env = {proc_val!r} (expected {expected!r})",
                )
            )
        elif user_val == expected:
            results.append(
                EnvCheckResult(
                    name=name,
                    expected=expected,
                    process_value=None,
                    user_value=user_val,
                    passed=True,
                    detail=f"Windows User env = {user_val!r} (open a new shell to inherit in process)",
                )
            )
        elif user_val is not None:
            results.append(
                EnvCheckResult(
                    name=name,
                    expected=expected,
                    process_value=None,
                    user_value=user_val,
                    passed=False,
                    detail=f"Windows User env = {user_val!r} (expected {expected!r})",
                )
            )
        else:
            results.append(
                EnvCheckResult(
                    name=name,
                    expected=expected,
                    process_value=None,
                    user_value=None,
                    passed=False,
                    detail=f"not set (set {name}={expected} in Windows User env and restart Ollama)",
                )
            )
    return results


def _find_running_model(running: list[RunningModelInfo], model_name: str) -> RunningModelInfo | None:
    for item in running:
        if item.name == model_name:
            return item
        if ":" not in model_name and item.name == f"{model_name}:latest":
            return item
    return None


def _gpu_split_detail(match: RunningModelInfo, num_ctx: int) -> str:
    """Build a context-aware GPU split message without suggesting 6144 if already <= 6144."""
    if num_ctx > 6144:
        return f"{match.gpu_percent:.1f}% GPU (CPU/GPU split at num_ctx={num_ctx}; lower num_ctx to 6144)"
    return (
        f"{match.gpu_percent:.1f}% GPU "
        f"(CPU/GPU split at num_ctx={num_ctx}; close other GPU apps to free VRAM)"
    )


def _evaluate_gpu_allocation(
    match: RunningModelInfo | None,
    config: LocalCodeConfig,
    *,
    skip_prompt: bool,
) -> tuple[str, str, bool]:
    """Evaluate /api/ps GPU placement; >= 70% GPU warns instead of failing."""
    if match is None:
        if skip_prompt:
            return (
                "[yellow]WARNING[/yellow]",
                f"{config.model} is not currently loaded (re-run without --skip-prompt)",
                True,
            )
        return ("[red]FAIL[/red]", f"{config.model} not loaded", False)

    if match.is_full_gpu:
        ctx_note = f", context={match.context_length}" if match.context_length else ""
        return (
            "[green]PASS[/green]",
            f"{match.gpu_percent:.1f}% GPU ({match.size_vram}/{match.size} bytes{ctx_note})",
            True,
        )

    if match.gpu_percent >= 70.0:
        return (
            "[yellow]WARNING[/yellow]",
            f"{match.gpu_percent:.1f}% GPU (CPU/GPU split at num_ctx={config.num_ctx})",
            True,
        )

    return ("[red]FAIL[/red]", _gpu_split_detail(match, config.num_ctx), False)


@app.callback(invoke_without_command=True)
def main(
    version: bool = typer.Option(False, "--version", help="Show localcode version and exit."),
) -> None:
    """Local, offline modular coding agent."""
    if version:
        console.print(f"localcode {__version__}")
        raise typer.Exit()


def _run_hardware_check(config: LocalCodeConfig, *, skip_prompt: bool) -> tuple[Table, bool]:
    """Run hardware/Ollama checks and return (Rich table, all_ok)."""
    table = Table(title="localcode hardware & runtime check")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Details")

    all_ok = True

    for env_res in inspect_ollama_env():
        status_text = "[green]PASS[/green]" if env_res.passed else "[red]FAIL[/red]"
        if not env_res.passed:
            all_ok = False
        table.add_row(f"Env: {env_res.name}", status_text, env_res.detail)

    with OllamaClient(config) as client:
        ollama_up = False
        try:
            version_info = client.check_health()
            ollama_up = True
            ver = version_info.get("version", "unknown")
            table.add_row("Ollama server", "[green]PASS[/green]", f"reachable at {config.ollama_url} (v{ver})")
        except OllamaError as exc:
            all_ok = False
            table.add_row("Ollama server", "[red]FAIL[/red]", str(exc))

        model_found = False
        if ollama_up:
            try:
                model_found = client.has_model(config.model)
                if model_found:
                    table.add_row("Model installed", "[green]PASS[/green]", config.model)
                else:
                    all_ok = False
                    table.add_row(
                        "Model installed",
                        "[red]FAIL[/red]",
                        f"{config.model} not found (run: ollama pull {config.model})",
                    )
            except OllamaError as exc:
                all_ok = False
                table.add_row("Model installed", "[red]FAIL[/red]", str(exc))

        if ollama_up and model_found and not skip_prompt:
            try:
                reply = client.chat(
                    [{"role": "user", "content": "Reply with OK."}],
                    temperature=0.0,
                    num_ctx=config.num_ctx,
                    num_predict=16,
                )
                preview = reply.strip().splitlines()[0] if reply.strip() else "(empty)"
                table.add_row(
                    f"Test prompt (num_ctx={config.num_ctx})",
                    "[green]PASS[/green]",
                    f"response: {preview[:60]}",
                )
            except OllamaError as exc:
                all_ok = False
                table.add_row(f"Test prompt (num_ctx={config.num_ctx})", "[red]FAIL[/red]", str(exc))

            try:
                running = client.get_running_models()
                match = _find_running_model(running, config.model)
                gpu_status, gpu_detail, gpu_ok = _evaluate_gpu_allocation(
                    match, config, skip_prompt=False
                )
                if not gpu_ok:
                    all_ok = False
                table.add_row("GPU allocation (/api/ps)", gpu_status, gpu_detail)
            except OllamaError as exc:
                all_ok = False
                table.add_row("GPU allocation (/api/ps)", "[red]FAIL[/red]", str(exc))

            try:
                probe = client.chat_structured(
                    [
                        {
                            "role": "user",
                            "content": 'Return JSON with status="ready" and ok=true.',
                        }
                    ],
                    _StructuredProbe,
                    num_ctx=config.num_ctx,
                    num_predict=64,
                )
                table.add_row(
                    "Structured output (Pydantic)",
                    "[green]PASS[/green]",
                    f"status={probe.status!r}, ok={probe.ok}",
                )
            except OllamaError as exc:
                all_ok = False
                table.add_row("Structured output (Pydantic)", "[red]FAIL[/red]", str(exc))

        elif ollama_up and model_found and skip_prompt:
            try:
                running = client.get_running_models()
                match = _find_running_model(running, config.model)
                gpu_status, gpu_detail, gpu_ok = _evaluate_gpu_allocation(
                    match, config, skip_prompt=True
                )
                if not gpu_ok:
                    all_ok = False
                table.add_row("GPU allocation (/api/ps)", gpu_status, gpu_detail)
            except OllamaError as exc:
                all_ok = False
                table.add_row("GPU allocation (/api/ps)", "[red]FAIL[/red]", str(exc))

    return table, all_ok


@app.command()
def check(
    skip_prompt: bool = typer.Option(
        False,
        "--skip-prompt",
        help="Skip sending a live prompt and structured-output probe to Ollama.",
    ),
) -> None:
    """Verify Ollama is running, model exists, env vars are set, and model fits on GPU."""
    config: LocalCodeConfig = load_config()
    table, all_ok = _run_hardware_check(config, skip_prompt=skip_prompt)
    console.print(table)
    if not all_ok:
        raise typer.Exit(code=1)


@app.command()
def init(
    gitignore: bool = typer.Option(
        True,
        "--gitignore/--no-gitignore",
        help="Add .agent/ to the project's .gitignore.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite existing .agent/ template files.",
    ),
    skip_check: bool = typer.Option(
        False,
        "--skip-check",
        help="Skip running the hardware check after creating .agent/.",
    ),
    prompt_check: bool = typer.Option(
        False,
        "--prompt-check",
        help="Include a live prompt and GPU check during init.",
    ),
) -> None:
    """Initialize .agent/ templates in the current working directory."""
    result = init_project(Path.cwd(), add_gitignore=gitignore, force=force)
    deps_label = ", ".join(result.dependency_files) if result.dependency_files else "none"
    console.print(f"[green]Initialized[/green] {result.agent_dir}")
    console.print(f"Detected language: [bold]{result.language}[/bold] | Dependency files: {deps_label}")
    if result.created_files:
        for path in result.created_files:
            console.print(f"  created: {path.relative_to(result.project_root)}")
    else:
        console.print("  (existing .agent/ template files kept; pass --force to overwrite)")
    if result.gitignore_updated:
        console.print("  updated: .gitignore (added .agent/)")

    if not skip_check:
        config = load_config(result.project_root)
        table, all_ok = _run_hardware_check(config, skip_prompt=not prompt_check)
        console.print(table)
        if not all_ok:
            console.print(
                "[yellow]Warning:[/yellow] Hardware check reported issues. "
                "Fix them and run `localcode check` before running modules."
            )


@app.command()
def run(
    module: str = typer.Argument(..., help="Module ID or prefix in .agent/modules/ (e.g. 01_user_model)."),
    run_name: str | None = typer.Option(
        None,
        "--run-name",
        help="Git run branch suffix (agent/<run-name>) and log folder name.",
    ),
    yes_dirty: bool = typer.Option(
        False,
        "--yes-dirty",
        help="Proceed even if the target project's git working tree has uncommitted changes.",
    ),
) -> None:
    """Run a single module spec end-to-end in the current project."""
    project_root = Path.cwd().resolve()
    config = load_config(project_root)

    try:
        spec_path = find_module_spec(project_root, module)
        spec = parse_module_spec(spec_path)
    except ModuleSpecError as exc:
        console.print(f"[red]Spec error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    def _confirm_dirty(reason: str) -> bool:
        if yes_dirty:
            return True
        return typer.confirm(f"{reason} Proceed anyway?", default=False)

    def _confirm_write(reason: str) -> bool:
        return typer.confirm(f"{reason}. Allow?", default=False)

    with OllamaClient(config) as client:
        try:
            final_state = run_module(
                project_root,
                spec,
                client=client,
                app_config=config,
                run_name=run_name,
                confirm_callback=_confirm_write,
                confirm_dirty=_confirm_dirty,
            )
        except GitError as exc:
            console.print(f"[red]Git error:[/red] {exc}")
            raise typer.Exit(code=1) from exc

    status = final_state["status"]
    color = "green" if status == "passing" else ("yellow" if status == "needs_user" else "red")
    console.print(f"[{color}]Module {spec.module_id}: {status.upper()}[/{color}]")
    if final_state.get("branch_name"):
        console.print(f"Branch: {final_state['branch_name']}")
    if final_state.get("commit_sha"):
        console.print(f"Commit: {final_state['commit_sha']}")
    console.print(f"Retries: {final_state['retry_count']} | Logs: {final_state['log_dir']}")
    if final_state.get("report"):
        console.print(final_state["report"])

    if status != "passing":
        raise typer.Exit(code=1)
