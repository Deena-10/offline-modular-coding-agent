"""Typer CLI entrypoint for localcode."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer
import yaml
from pydantic import BaseModel
from rich.console import Console
from rich.table import Table

from localcode import __version__
from localcode.config import LocalCodeConfig, load_config
from localcode.git_ops import GitError
from localcode.graph.workflow import run_module
from localcode.llm.client import OllamaClient, OllamaError, RunningModelInfo
from localcode.planner import PlanValidationError, plan_feature, write_approved_plan
from localcode.runner import check_dependencies_passing, reset_module, run_all_modules
from localcode.sandbox import (
    SandboxError,
    build_sandbox_image,
    check_docker_daemon,
    check_docker_disk_space,
    check_non_throwaway_project,
    check_rebuild_needed,
    docker_image_exists,
    get_docker_image_size,
    list_labeled_sandbox_images,
    remove_labeled_sandbox_image,
    resolve_docker_image,
)
from localcode.supply_chain import REPO_ROOT as _DEFAULT_REPO_ROOT
from localcode.supply_chain import audit_supply_chain
from localcode.watcher import watch_modules
from localcode.workspace import (
    ModuleSpec,
    ModuleSpecError,
    discover_module_specs,
    find_module_spec,
    init_project,
    load_status,
    parse_module_spec,
    resolve_in_jail,
    update_module_status,
)

app = typer.Typer(
    name="localcode",
    help="Local, offline modular coding agent powered by Ollama.",
    no_args_is_help=True,
)
sandbox_app = typer.Typer(
    name="sandbox",
    help="Manage the optional Docker test sandbox.",
    no_args_is_help=True,
)
app.add_typer(sandbox_app, name="sandbox")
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


def _is_loopback_ollama_host(raw: str) -> bool:
    """Return True if raw OLLAMA_HOST / URL value is empty or binds only loopback."""
    val = raw.strip()
    if not val:
        return True
    if "://" in val:
        from urllib.parse import urlparse

        parsed = urlparse(val)
        host = (parsed.hostname or "").lower()
    else:
        # Forms: 127.0.0.1, 127.0.0.1:11434, localhost:11434, [::1]:11434, 0.0.0.0, :11434
        if val.startswith("["):
            host = val.split("]", 1)[0].lstrip("[").lower()
        elif val.count(":") == 1:
            host = val.split(":", 1)[0].strip().lower()
        elif ":" not in val:
            host = val.lower()
        else:
            host = val.lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def check_ollama_host_loopback(
    config: LocalCodeConfig | None = None,
    *,
    environ: dict[str, str] | None = None,
    user_env_reader: Any | None = None,
) -> HealthCheckItem:
    """Verify Ollama is bound to loopback 127.0.0.1 only (never 0.0.0.0 / *)."""
    env = environ if environ is not None else dict(os.environ)
    read_user = user_env_reader if user_env_reader is not None else _read_windows_user_env

    proc_host = env.get("OLLAMA_HOST")
    user_host = read_user("OLLAMA_HOST") if proc_host is None else None
    effective_host = proc_host if proc_host is not None else user_host

    if effective_host is not None and not _is_loopback_ollama_host(effective_host):
        return HealthCheckItem(
            name="OLLAMA_HOST (localhost only)",
            status="FAIL",
            detail=(
                f"OLLAMA_HOST={effective_host!r} exposes Ollama beyond localhost! "
                "Set OLLAMA_HOST=127.0.0.1:11434 and restart Ollama."
            ),
        )
    if config is not None and not _is_loopback_ollama_host(config.ollama_url):
        return HealthCheckItem(
            name="OLLAMA_HOST (localhost only)",
            status="FAIL",
            detail=f"ollama_url={config.ollama_url!r} is not loopback 127.0.0.1.",
        )
    shown = effective_host if effective_host is not None else "127.0.0.1 (default)"
    return HealthCheckItem(
        name="OLLAMA_HOST (localhost only)",
        status="PASS",
        detail=f"Loopback only ({shown})",
    )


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


@dataclass(frozen=True)
class HealthCheckItem:
    """Single structured check row shared by `localcode check` and the local web UI."""

    name: str
    status: str  # "PASS" | "WARNING" | "FAIL"
    detail: str


def _plain_status(rich_status: str) -> str:
    if "PASS" in rich_status:
        return "PASS"
    if "WARNING" in rich_status:
        return "WARNING"
    return "FAIL"


def collect_health_report(
    config: LocalCodeConfig,
    *,
    skip_prompt: bool,
    project_root: Path | None = None,
    always_check_docker: bool = False,
    client_factory: Any | None = None,
) -> tuple[list[HealthCheckItem], bool, float | None]:
    """Run hardware, Ollama, GPU, and Docker checks; return (items, all_ok, gpu_percent)."""
    items: list[HealthCheckItem] = []
    all_ok = True
    gpu_percent: float | None = None

    for env_res in inspect_ollama_env():
        if not env_res.passed:
            all_ok = False
        items.append(
            HealthCheckItem(
                name=f"Env: {env_res.name}",
                status="PASS" if env_res.passed else "FAIL",
                detail=env_res.detail,
            )
        )

    ollama_host_item = check_ollama_host_loopback(config)
    if ollama_host_item.status == "FAIL":
        all_ok = False
    items.append(ollama_host_item)

    factory = client_factory or OllamaClient
    with factory(config) as client:
        ollama_up = False
        try:
            version_info = client.check_health()
            ollama_up = True
            ver = version_info.get("version", "unknown")
            items.append(
                HealthCheckItem("Ollama server", "PASS", f"reachable at {config.ollama_url} (v{ver})")
            )
        except OllamaError as exc:
            all_ok = False
            items.append(HealthCheckItem("Ollama server", "FAIL", str(exc)))

        model_found = False
        if ollama_up:
            try:
                model_found = client.has_model(config.model)
                if model_found:
                    items.append(HealthCheckItem("Model installed", "PASS", config.model))
                else:
                    all_ok = False
                    items.append(
                        HealthCheckItem(
                            "Model installed",
                            "FAIL",
                            f"{config.model} not found (run: ollama pull {config.model})",
                        )
                    )
            except OllamaError as exc:
                all_ok = False
                items.append(HealthCheckItem("Model installed", "FAIL", str(exc)))

        if ollama_up and model_found and not skip_prompt:
            try:
                reply = client.chat(
                    [{"role": "user", "content": "Reply with OK."}],
                    temperature=0.0,
                    num_ctx=config.num_ctx,
                    num_predict=16,
                )
                preview = reply.strip().splitlines()[0] if reply.strip() else "(empty)"
                items.append(
                    HealthCheckItem(
                        f"Test prompt (num_ctx={config.num_ctx})",
                        "PASS",
                        f"response: {preview[:60]}",
                    )
                )
            except OllamaError as exc:
                all_ok = False
                items.append(HealthCheckItem(f"Test prompt (num_ctx={config.num_ctx})", "FAIL", str(exc)))

            try:
                running = client.get_running_models()
                match = _find_running_model(running, config.model)
                if match is not None:
                    gpu_percent = match.gpu_percent
                gpu_status, gpu_detail, gpu_ok = _evaluate_gpu_allocation(
                    match, config, skip_prompt=False
                )
                if not gpu_ok:
                    all_ok = False
                items.append(HealthCheckItem("GPU allocation (/api/ps)", _plain_status(gpu_status), gpu_detail))
            except OllamaError as exc:
                all_ok = False
                items.append(HealthCheckItem("GPU allocation (/api/ps)", "FAIL", str(exc)))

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
                items.append(
                    HealthCheckItem(
                        "Structured output (Pydantic)",
                        "PASS",
                        f"status={probe.status!r}, ok={probe.ok}",
                    )
                )
            except OllamaError as exc:
                all_ok = False
                items.append(HealthCheckItem("Structured output (Pydantic)", "FAIL", str(exc)))

        elif ollama_up and model_found and skip_prompt:
            try:
                running = client.get_running_models()
                match = _find_running_model(running, config.model)
                if match is not None:
                    gpu_percent = match.gpu_percent
                gpu_status, gpu_detail, gpu_ok = _evaluate_gpu_allocation(
                    match, config, skip_prompt=True
                )
                if not gpu_ok:
                    all_ok = False
                items.append(HealthCheckItem("GPU allocation (/api/ps)", _plain_status(gpu_status), gpu_detail))
            except OllamaError as exc:
                all_ok = False
                items.append(HealthCheckItem("GPU allocation (/api/ps)", "FAIL", str(exc)))

    if config.sandbox == "docker" or always_check_docker:
        root = (project_root or Path.cwd()).resolve()
        daemon_ok, daemon_detail = check_docker_daemon()
        if daemon_ok:
            items.append(HealthCheckItem("Docker daemon", "PASS", daemon_detail))
            image_name = resolve_docker_image(config, root)
            if docker_image_exists(image_name):
                img_size = get_docker_image_size(image_name)
                img_detail = f"{image_name} ({img_size})" if img_size else image_name
                items.append(HealthCheckItem("Docker sandbox image", "PASS", img_detail))
                needs_rebuild, rebuild_msg = check_rebuild_needed(root, image_name)
                items.append(
                    HealthCheckItem(
                        "Sandbox requirements hash",
                        "WARNING" if needs_rebuild else "PASS",
                        rebuild_msg,
                    )
                )
            else:
                if config.sandbox == "docker":
                    all_ok = False
                items.append(
                    HealthCheckItem(
                        "Docker sandbox image",
                        "FAIL" if config.sandbox == "docker" else "WARNING",
                        f"Image '{image_name}' not found. Run `localcode sandbox build`.",
                    )
                )
            disk_ok, _free_gb, disk_msg = check_docker_disk_space()
            items.append(
                HealthCheckItem(
                    "Docker disk space",
                    "PASS" if disk_ok else "WARNING",
                    disk_msg,
                )
            )
        else:
            if config.sandbox == "docker":
                all_ok = False
            items.append(
                HealthCheckItem(
                    "Docker daemon",
                    "FAIL" if config.sandbox == "docker" else "WARNING",
                    f"{daemon_detail}. Start Docker Desktop and retry.",
                )
            )

    return items, all_ok, gpu_percent


def _run_hardware_check(
    config: LocalCodeConfig,
    *,
    skip_prompt: bool,
    project_root: Path | None = None,
) -> tuple[Table, bool]:
    """Run hardware/Ollama checks and return (Rich table, all_ok)."""
    items, all_ok, _ = collect_health_report(
        config, skip_prompt=skip_prompt, project_root=project_root
    )
    table = Table(title="localcode hardware & runtime check")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Details")

    color_map = {"PASS": "green", "WARNING": "yellow", "FAIL": "red"}
    for item in items:
        color = color_map.get(item.status, "white")
        table.add_row(item.name, f"[{color}]{item.status}[/{color}]", item.detail)

    return table, all_ok


@sandbox_app.command("build")
def sandbox_build() -> None:
    """Generate .agent/sandbox/Dockerfile and build the project's Docker sandbox image."""
    project_root = Path.cwd().resolve()
    config = load_config(project_root)
    try:
        result = build_sandbox_image(project_root, config)
    except SandboxError as exc:
        console.print(f"[red]Sandbox build failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]Built Docker image[/green] {result.image_name}")
    console.print(f"Dockerfile: {result.dockerfile_path.relative_to(project_root)}")
    console.print(f"Requirements hash: {result.requirements_hash}")


@sandbox_app.command("clean")
def sandbox_clean() -> None:
    """List localcode-labeled Docker images and remove them only after per-image confirmation."""
    images = list_labeled_sandbox_images()
    if not images:
        console.print("No localcode-labeled Docker images found.")
        return

    table = Table(title="LocalCode Sandbox Images")
    table.add_column("Image")
    table.add_column("ID")
    table.add_column("Size")
    table.add_column("Project")
    for img in images:
        ref = f"{img['repository']}:{img['tag']}"
        table.add_row(ref, img["id"], img["size"], img["project"])
    console.print(table)

    removed = 0
    for img in images:
        ref = f"{img['repository']}:{img['tag']}"
        if typer.confirm(
            f"Remove Docker image {ref} ({img['size']}, project={img['project']})?",
            default=False,
        ):
            ok, msg = remove_labeled_sandbox_image(img["id"])
            if ok:
                console.print(f"[green]Removed[/green] {ref} ({img['id']})")
                removed += 1
            else:
                console.print(f"[red]Failed to remove {ref}:[/red] {msg}")
        else:
            console.print(f"Skipped {ref}")
    console.print(f"Done. Removed {removed} of {len(images)} image(s).")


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
def plan(
    feature: str = typer.Argument(..., help="Feature request to split into draft module specs."),
    yes_dirty: bool = typer.Option(
        False,
        "--yes-dirty",
        help="Proceed even if the target project's git working tree has uncommitted changes.",
    ),
) -> None:
    """Plan a feature into validated module specs and write them only after approval."""
    project_root = Path.cwd().resolve()
    config = load_config(project_root)

    def _confirm_dirty(reason: str) -> bool:
        if yes_dirty:
            return True
        return typer.confirm(f"{reason} Proceed anyway?", default=False)

    with OllamaClient(config) as client:
        try:
            feature_plan = plan_feature(
                project_root,
                feature,
                client=client,
                app_config=config,
                confirm_dirty=_confirm_dirty,
            )
        except (GitError, PlanValidationError, ValueError) as exc:
            console.print(f"[red]Plan failed:[/red] {exc}")
            raise typer.Exit(code=1) from exc

    table = Table(title="Proposed Feature Plan (draft — not yet written)")
    table.add_column("Module ID", style="bold")
    table.add_column("Title")
    table.add_column("Files")
    table.add_column("Allowed Imports")
    table.add_column("Depends On")
    table.add_column("Examples", justify="right")

    for mod in feature_plan.modules:
        files_str = "\n".join(f"{f.action}: {f.path}" for f in mod.files)
        imp_str = ", ".join(mod.allowed_imports) if mod.allowed_imports else "(stdlib)"
        dep_str = ", ".join(mod.depends_on) if mod.depends_on else "-"
        table.add_row(mod.id, mod.name, files_str, imp_str, dep_str, str(len(mod.examples)))

    console.print(table)
    for mod in feature_plan.modules:
        console.print(f"\n[bold]{mod.id}[/bold]: {mod.goal}")
        console.print("  Acceptance criteria: " + "; ".join(mod.acceptance_criteria))
        console.print("  Examples: " + " | ".join(mod.examples))

    approved = typer.confirm(
        "Approve and write these draft module specs to .agent/modules/?",
        default=False,
    )
    if not approved:
        console.print("Plan rejected; no files written to .agent/modules/.")
        raise typer.Exit(code=1)

    written = write_approved_plan(project_root, feature_plan)
    for path in written:
        console.print(f"  [green]wrote[/green] {path.relative_to(project_root)}")
    console.print("Run `localcode run` to execute the approved specs.")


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

    config_path = result.agent_dir / "config.yaml"
    if config_path.is_file() and (config_path in result.created_files or force):
        try:
            enable_docker = typer.confirm(
                "Enable Docker sandbox (sandbox: docker) for isolated test runs?",
                default=False,
            )
        except (typer.Abort, EOFError):
            enable_docker = False
        if enable_docker:
            cfg_dict = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            if isinstance(cfg_dict, dict):
                cfg_dict["sandbox"] = "docker"
                config_path.write_text(yaml.safe_dump(cfg_dict, sort_keys=False), encoding="utf-8")
                console.print(
                    "  updated: .agent/config.yaml (enabled sandbox: docker; run `localcode sandbox build`)"
                )

    if not skip_check:
        config = load_config(result.project_root)
        table, all_ok = _run_hardware_check(
            config, skip_prompt=not prompt_check, project_root=result.project_root
        )
        console.print(table)
        if not all_ok:
            console.print(
                "[yellow]Warning:[/yellow] Hardware check reported issues. "
                "Fix them and run `localcode check` before running modules."
            )


@app.command()
def run(
    module: str | None = typer.Argument(
        None,
        help="Module ID or prefix in .agent/modules/. Omit to run all pending modules in order.",
    ),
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
    """Run one module or all pending modules (01_*..NN_*) end-to-end."""
    project_root = Path.cwd().resolve()
    config = load_config(project_root)

    if config.sandbox == "none":
        non_throwaway, reason = check_non_throwaway_project(project_root)
        if non_throwaway:
            console.print(
                f"[yellow]WARNING:[/yellow] Running with sandbox: none on a non-throwaway project "
                f"({reason}). Tests execute directly on your host; consider enabling `sandbox: docker`."
            )

    def _confirm_dirty(reason: str) -> bool:
        if yes_dirty:
            return True
        return typer.confirm(f"{reason} Proceed anyway?", default=False)

    def _confirm_write(reason: str) -> bool:
        return typer.confirm(f"{reason}. Allow?", default=False)

    if module is None:
        with OllamaClient(config) as client:
            try:
                multi_res = run_all_modules(
                    project_root,
                    client=client,
                    app_config=config,
                    run_name=run_name,
                    confirm_callback=_confirm_write,
                    confirm_dirty=_confirm_dirty,
                    event_callback=console.print,
                )
            except (GitError, ModuleSpecError) as exc:
                console.print(f"[red]Run error:[/red] {exc}")
                raise typer.Exit(code=1) from exc

        summary = Table(title=f"localcode multi-module run ({multi_res.run_name})")
        summary.add_column("Module", style="bold")
        summary.add_column("Status")
        summary.add_column("Retries", justify="right")
        summary.add_column("Details")
        for item in multi_res.outcomes:
            label = "PASSING (skipped)" if item.skipped else item.status.upper()
            color = (
                "green"
                if item.status == "passing"
                else ("yellow" if item.status in {"needs_user", "blocked"} else "red")
            )
            detail = (item.report.splitlines()[0] if item.report else item.commit_sha[:7]) or "-"
            summary.add_row(item.module_id, f"[{color}]{label}[/{color}]", str(item.retry_count), detail)
        console.print(summary)
        if not multi_res.all_passed:
            raise typer.Exit(code=1)
        return

    try:
        spec_path = find_module_spec(project_root, module)
        spec = parse_module_spec(spec_path)
    except ModuleSpecError as exc:
        console.print(f"[red]Spec error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if spec.depends_on:
        discovered_ids = {s.module_id for _, s in discover_module_specs(project_root)}
        deps_ok, _, block_reason = check_dependencies_passing(project_root, spec, discovered_ids)
        if not deps_ok:
            update_module_status(
                project_root,
                spec.module_id,
                "blocked",
                last_error=block_reason,
                retry_count=0,
                files=[pf.path for pf in spec.production_files],
            )
            console.print(f"[red]Module {spec.module_id}: BLOCKED[/red]\n{block_reason}")
            raise typer.Exit(code=1)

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

    st = final_state["status"]
    color = "green" if st == "passing" else ("yellow" if st == "needs_user" else "red")
    console.print(f"[{color}]Module {spec.module_id}: {st.upper()}[/{color}]")
    if final_state.get("branch_name"):
        console.print(f"Branch: {final_state['branch_name']}")
    if final_state.get("commit_sha"):
        console.print(f"Commit: {final_state['commit_sha']}")
    console.print(f"Retries: {final_state['retry_count']} | Logs: {final_state['log_dir']}")
    if final_state.get("report"):
        console.print(final_state["report"])

    if st != "passing":
        raise typer.Exit(code=1)


def _format_status_badge(status_str: str) -> str:
    upper = status_str.upper()
    colors = {
        "passing": "green",
        "pending": "cyan",
        "running": "blue",
        "needs_user": "yellow",
        "blocked": "red",
        "failed": "red",
    }
    color = colors.get(status_str, "white")
    return f"[{color}]{upper}[/{color}]"


@app.command()
def status() -> None:
    """Show each module's status, retries, and last error summary."""
    project_root = Path.cwd().resolve()
    modules_dir = resolve_in_jail(project_root, ".agent/modules")
    status_data = load_status(project_root).get("modules", {})

    rows: list[tuple[str, str, str, int, str]] = []
    seen_ids: set[str] = set()

    if modules_dir.is_dir():
        from localcode.workspace import _module_sort_key

        for path in sorted(modules_dir.glob("*.md"), key=_module_sort_key):
            mod_id = path.stem
            deps_label = "-"
            spec_err = ""
            try:
                parsed: ModuleSpec = parse_module_spec(path)
                mod_id = parsed.module_id
                deps_label = ", ".join(parsed.depends_on) if parsed.depends_on else "-"
            except ModuleSpecError as exc:
                spec_err = str(exc)

            seen_ids.add(mod_id)
            entry = status_data.get(mod_id, {})
            if not isinstance(entry, dict):
                entry = {}
            mod_status = str(entry.get("status", "pending"))
            retries = int(entry.get("retry_count", 0))
            last_err = str(entry.get("last_error", "")).strip() or spec_err
            err_summary = (last_err.splitlines()[0][:100] if last_err else "-")
            rows.append((mod_id, deps_label, mod_status, retries, err_summary))

    for mod_id in sorted(status_data):
        if mod_id in seen_ids:
            continue
        entry = status_data.get(mod_id, {})
        if not isinstance(entry, dict):
            continue
        mod_status = str(entry.get("status", "pending"))
        retries = int(entry.get("retry_count", 0))
        last_err = str(entry.get("last_error", "")).strip()
        err_summary = (last_err.splitlines()[0][:100] if last_err else "-")
        rows.append((mod_id, "-", mod_status, retries, err_summary))

    if not rows:
        console.print("No modules found in .agent/modules/ or .agent/status.json.")
        return

    table = Table(title="localcode module status")
    table.add_column("Module", style="bold")
    table.add_column("Depends On")
    table.add_column("Status")
    table.add_column("Retries", justify="right")
    table.add_column("Last Error")
    for mod_id, deps_label, mod_status, retries, err_summary in rows:
        table.add_row(
            mod_id,
            deps_label,
            _format_status_badge(mod_status),
            str(retries),
            err_summary,
        )
    console.print(table)


@app.command()
def reset(
    module: str = typer.Argument(..., help="Module ID or prefix to roll back to last passing commit."),
) -> None:
    """Roll back a module to the last passing commit on an agent/ branch and set it to pending."""
    project_root = Path.cwd().resolve()
    config = load_config(project_root)

    try:
        res = reset_module(
            project_root,
            module,
            confirm_callback=lambda msg: typer.confirm(msg, default=False),
            app_config=config,
        )
    except (GitError, ModuleSpecError) as exc:
        console.print(f"[red]Reset error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if not res.confirmed:
        console.print("Reset cancelled; working tree and status.json unchanged.")
        return

    reset_list = ", ".join(res.reset_modules)
    console.print(
        f"[green]Reset {res.module_id}[/green] on {res.branch} to {res.restored_commit[:7]} "
        f"(set pending: {reset_list})."
    )


@app.command()
def watch(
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
    debounce: float = typer.Option(
        3.0,
        "--debounce",
        help="Seconds a saved module spec must remain unchanged before running.",
    ),
    poll_interval: float = typer.Option(
        0.5,
        "--poll-interval",
        help="Seconds between .agent/modules/ directory polls.",
    ),
) -> None:
    """Watch .agent/modules/ and run new or changed module specs after debounce."""
    project_root = Path.cwd().resolve()
    config = load_config(project_root)

    def _confirm_dirty(reason: str) -> bool:
        if yes_dirty:
            return True
        return typer.confirm(f"{reason} Proceed anyway?", default=False)

    def _confirm_write(reason: str) -> bool:
        return typer.confirm(f"{reason}. Allow?", default=False)

    with OllamaClient(config) as client:
        try:
            watch_modules(
                project_root,
                client=client,
                app_config=config,
                run_name=run_name,
                poll_interval=poll_interval,
                debounce_seconds=debounce,
                confirm_callback=_confirm_write,
                confirm_dirty=_confirm_dirty,
                event_callback=console.print,
            )
        except KeyboardInterrupt:
            console.print("Stopped watching .agent/modules/.")


@app.command()
def ui(
    port: int = typer.Option(8765, "--port", help="Local loopback port for the web UI (0 = random free port)."),
    desktop: bool = typer.Option(False, "--desktop", help="Run in desktop-managed token and folder-grant mode."),
) -> None:
    """Start the offline local web UI bound strictly to 127.0.0.1."""
    from localcode.ui import start_ui_server

    project_root = None if desktop else Path.cwd().resolve()
    if not desktop:
        console.print(f"[green]Starting localcode web UI[/green] at http://127.0.0.1:{port} for {project_root}")
    start_ui_server(project_root, host="127.0.0.1", port=port, desktop_mode=desktop)


@app.command()
def audit(
    repo_root: Path | None = typer.Option(
        None,
        "--repo",
        help="Path to the localcode repository root (defaults to current repo).",
    ),
) -> None:
    """Audit Python & Rust dependencies against requirements.lock and Cargo.lock offline."""
    root = (repo_root or Path.cwd()).resolve()
    if not (root / "pyproject.toml").is_file():
        root = Path(__file__).resolve().parent.parent.parent

    result = audit_supply_chain(root)
    table = Table(title=f"localcode supply-chain audit ({root})")
    table.add_column("Ecosystem")
    table.add_column("Package")
    table.add_column("Declared")
    table.add_column("Locked")
    table.add_column("Hashes", justify="right")
    table.add_column("Status")

    color_map = {"OK": "green"}
    for row in result.rows:
        color = color_map.get(row.status, "red")
        table.add_row(
            row.ecosystem,
            row.name,
            row.declared_spec,
            row.locked_version,
            str(row.hash_count),
            f"[{color}]{row.status}[/{color}]",
        )
    console.print(table)
    if result.flags:
        for flag in result.flags:
            console.print(f"[red]FLAG:[/red] {flag}")
        raise typer.Exit(code=1)
    console.print("[green]All declared Python & Rust dependencies verified against lock files.[/green]")


if __name__ == "__main__":
    app()

