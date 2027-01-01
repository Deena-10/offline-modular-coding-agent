"""Phase 10 & 11 local offline FastAPI web UI bound strictly to 127.0.0.1."""

from __future__ import annotations

import hmac
import os
import socket
import threading
import traceback
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from localcode.adapters import get_adapter, list_adapters, list_disabled_adapters
from localcode.audit_log import append_audit_event, read_audit_events
from localcode.budget import (
    PRIORITY_FILE_TREE,
    PRIORITY_MODULE_SPEC,
    PRIORITY_SIGNATURES,
    PRIORITY_SYSTEM,
    PRIORITY_TARGET_FILES,
    ContextSection,
    pack_context,
    prompt_budget_for_ctx,
)
from localcode.config import LocalCodeConfig, load_config
from localcode.git_ops import (
    DirtyWorkingTreeError,
    GitError,
    accept_agent_branch,
    current_branch,
    get_git_diff,
    get_head_commit,
    is_dirty,
    is_git_repo,
    list_dirty_paths,
    preview_accept_diff,
    rollback_to_commit,
    undo_accepted_merge,
)
from localcode.graph.workflow import run_module
from localcode.import_validator import validate_planned_imports
from localcode.llm.client import OllamaClient, OllamaError
from localcode.llm.schemas import FeaturePlan, PlannedModule
from localcode.planner import (
    PlanValidationError,
    detect_missing_plan_dependencies,
    plan_feature,
    render_module_spec_markdown,
    validate_feature_plan,
    write_approved_plan,
)
from localcode.runner import check_dependencies_passing, reset_module, run_all_modules
from localcode.sandbox import (
    SandboxError,
    build_sandbox_image,
    check_docker_daemon,
    check_non_throwaway_project,
    docker_image_exists,
    resolve_docker_image,
)
from localcode.symbol_indexer import format_signatures_for_prompt, load_context_map
from localcode.workspace import (
    ModuleSpecError,
    PathJailError,
    _module_sort_key,
    discover_module_specs,
    find_module_spec,
    init_project,
    load_status,
    parse_module_spec,
    parse_module_spec_text,
    resolve_in_jail,
    update_module_status,
    update_status_meta,
)

STATIC_DIR = Path(__file__).resolve().parent / "ui_static"
ALLOWED_BIND_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
AI_DRAFT_WARNING = (
    "AI-drafted spec with UNVERIFIED examples. Review and fix the examples and acceptance criteria before running."
)
_LOCALCODE_REPO_ROOT = Path(__file__).resolve().parent.parent.parent

SPEC_TEMPLATE = """# Module: Example Module
Language: python
## Goal
One or two clear sentences describing what this module provides.
## Files
- create: src/app/example.py
- tests: tests/test_example.py
## Allowed imports
- typing
## Interfaces
- def example_fn(value: str) -> str
## Depends on
- (none)
## Acceptance criteria
- example_fn strips surrounding whitespace and raises ValueError on blank input
## Examples
- example_fn("  hi  ") -> "hi"
- example_fn("world") -> "world"
- example_fn("   ") -> raises ValueError
"""


class ProjectSelectRequest(BaseModel):
    path: str = Field(min_length=1)
    init_if_missing: bool = True


class GrantRequest(BaseModel):
    path: str = Field(min_length=1)
    confirmed: bool = False
    init_if_missing: bool = False


class ProjectInitRequest(BaseModel):
    confirmed: bool = False
    init_git: bool = False
    project_root: str | None = None


class SpecValidateRequest(BaseModel):
    module_id: str = "draft"
    markdown: str = ""
    project_root: str | None = None


class SpecSaveRequest(BaseModel):
    module_id: str = Field(min_length=1)
    markdown: str = Field(min_length=1)
    project_root: str | None = None


class PlanDraftRequest(BaseModel):
    feature: str = Field(min_length=1)
    yes_dirty: bool = False
    project_root: str | None = None


class PlanModulesPayload(BaseModel):
    modules: list[PlannedModule]
    project_root: str | None = None
    confirm_dependency_warnings: bool = False


class RunModuleRequest(BaseModel):
    module_id: str | None = None
    yes_dirty: bool = False
    confirm_writes: bool = False
    run_name: str | None = None
    project_root: str | None = None


class ResetRequest(BaseModel):
    module_id: str = Field(min_length=1)
    confirm: bool = False
    project_root: str | None = None


class NewProjectRequest(BaseModel):
    parent_dir: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=64)
    confirmed: bool = False


class AskRequest(BaseModel):
    question: str = Field(min_length=1)
    files: list[str] = Field(default_factory=list)
    history: list[dict[str, str]] = Field(default_factory=list)
    project_root: str | None = None


class MergeRequest(BaseModel):
    confirm: bool = False
    base_branch: str | None = None
    project_root: str | None = None


class MergeUndoRequest(BaseModel):
    safety_tag: str = Field(min_length=1)
    confirm: bool = False
    base_branch: str | None = None
    project_root: str | None = None


_SAFE_PROJECT_NAME_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _protected_system_dirs() -> list[tuple[str, Path]]:
    """Return protected OS/user directories that must never be granted as workspaces."""
    candidates: list[tuple[str, str | Path | None]] = [
        ("C:\\Windows", os.environ.get("WINDIR") or os.environ.get("SystemRoot") or "C:\\Windows"),
        ("Program Files", os.environ.get("ProgramFiles") or "C:\\Program Files"),
        ("Program Files (x86)", os.environ.get("ProgramFiles(x86)") or "C:\\Program Files (x86)"),
        ("ProgramW6432", os.environ.get("ProgramW6432")),
        ("ProgramData", os.environ.get("ProgramData") or "C:\\ProgramData"),
        ("AppData", os.environ.get("APPDATA")),
        ("LocalAppData", os.environ.get("LOCALAPPDATA")),
        ("AppData", Path.home() / "AppData"),
    ]
    out: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for label, raw in candidates:
        if not raw:
            continue
        try:
            resolved = Path(raw).resolve()
        except OSError:
            continue
        # Walk up to AppData root if APPDATA/LOCALAPPDATA points to Roaming/Local
        if label in {"AppData", "LocalAppData"} and resolved.parent.name.lower() == "appdata":
            resolved = resolved.parent
        if resolved not in seen:
            seen.add(resolved)
            out.append((label, resolved))
    return out


def validate_safe_project_folder(
    candidate: Path | str,
    *,
    repo_root: Path | None = None,
) -> Path:
    """Validate candidate is a real directory and refuse all dangerous/protected paths."""
    raw_path = Path(candidate).expanduser()
    if not raw_path.exists():
        raise HTTPException(status_code=400, detail=f"Directory does not exist: {raw_path}")
    resolved = raw_path.resolve()
    if not resolved.is_dir():
        raise HTTPException(status_code=400, detail=f"Path is not a directory: {resolved}")

    # 1. Drive roots (e.g. C:\, D:\, /)
    if resolved == Path(resolved.anchor) or len(resolved.parts) <= 1:
        raise HTTPException(
            status_code=403,
            detail=f"Refused dangerous folder: drive root {str(resolved)!r} cannot be granted.",
        )

    # 2. User home folder itself
    home = Path.home().resolve()
    if resolved == home:
        raise HTTPException(
            status_code=403,
            detail=f"Refused dangerous folder: your user home folder ({home}) itself cannot be granted.",
        )

    # 3. Any folder inside the localcode repo
    repo = (repo_root or _LOCALCODE_REPO_ROOT).resolve()
    if resolved == repo or resolved.is_relative_to(repo):
        raise HTTPException(
            status_code=403,
            detail=f"Refused dangerous folder: {resolved} is inside the localcode repository ({repo}).",
        )

    # 4. System and AppData directories (exact or nested inside)
    for label, protected in _protected_system_dirs():
        if resolved == protected or resolved.is_relative_to(protected):
            raise HTTPException(
                status_code=403,
                detail=f"Refused dangerous folder: {resolved} is inside protected directory {label} ({protected}).",
            )

    return resolved


class _StopRequestedError(OllamaError):
    """Raised cleanly when user cancels an active UI job."""


class _StoppableClientProxy:
    """Wrap an LLM client to abort cleanly between calls when Stop is pressed."""

    def __init__(self, inner: Any, stop_event: threading.Event) -> None:
        self._inner = inner
        self._stop = stop_event

    def _check(self) -> None:
        if self._stop.is_set():
            raise _StopRequestedError("Job stopped by user.")

    def chat(self, *args: Any, **kwargs: Any) -> str:
        self._check()
        res = self._inner.chat(*args, **kwargs)
        self._check()
        return res

    def chat_structured(self, *args: Any, **kwargs: Any) -> Any:
        self._check()
        if hasattr(self._inner, "chat_structured"):
            res = self._inner.chat_structured(*args, **kwargs)
            self._check()
            return res
        raise AttributeError("Inner client has no chat_structured")


@dataclass
class JobSnapshot:
    """Current or most recent UI execution job state."""

    job_id: str = ""
    running: bool = False
    mode: str = "idle"
    run_name: str = ""
    current_module: str = ""
    status: str = "idle"
    error: str = ""
    events: list[str] = field(default_factory=list)
    outcomes: list[dict[str, Any]] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""


class _UIRuntime:
    """Thread-safe holder for granted project root, auth config, and single active job."""

    def __init__(
        self,
        project_root: Path | None,
        *,
        desktop_mode: bool = False,
        auth_token: str | None = None,
        bound_port: int | None = None,
        client_factory: Callable[[LocalCodeConfig], Any] | None = None,
    ) -> None:
        self.lock = threading.Lock()
        self.desktop_mode = desktop_mode
        self.auth_token = auth_token
        self.bound_port = bound_port
        self.granted_root: Path | None = (
            None if desktop_mode else (project_root or Path.cwd()).resolve()
        )
        self.client_factory = client_factory or (lambda cfg: OllamaClient(cfg))
        self.job = JobSnapshot()
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None

    def require_root(self, claimed_root: str | None = None) -> Path:
        """Return currently granted project root, or raise 403 if ungranted or mismatched."""
        with self.lock:
            root = self.granted_root
        if root is None:
            raise HTTPException(
                status_code=403,
                detail="No project folder is granted for this session. Pick and confirm a folder first.",
            )
        if claimed_root is not None:
            try:
                claimed = Path(claimed_root).expanduser().resolve()
            except OSError as exc:
                raise HTTPException(status_code=403, detail=f"Invalid project path: {exc}") from exc
            if claimed != root:
                raise HTTPException(
                    status_code=403,
                    detail=f"Path {claimed} is outside the granted folder ({root}).",
                )
        return root

    def open_client(self, config: LocalCodeConfig) -> Any:
        return self.client_factory(config)

    def _infer_step_label(self, filename: str) -> str:
        lower = filename.lower()
        if "_coder_" in lower:
            return "coder"
        if "_tester_" in lower:
            return "tester"
        if "_test_run" in lower:
            return "tests"
        if "_fixer" in lower:
            return "fixer"
        if "_reviewer" in lower:
            return "reviewer"
        if "_test_edit" in lower:
            return "fixer"
        return "step"

    def collect_log_steps(self, root: Path | None, run_name: str) -> list[dict[str, Any]]:
        if root is None or not run_name:
            return []
        try:
            run_dir = resolve_in_jail(root, f".agent/logs/{run_name}")
        except PathJailError:
            return []
        if not run_dir.is_dir():
            return []
        steps: list[dict[str, Any]] = []
        for mod_dir in sorted(p for p in run_dir.iterdir() if p.is_dir()):
            for log_file in sorted(mod_dir.glob("*.txt")):
                steps.append(
                    {
                        "module_id": mod_dir.name,
                        "step": self._infer_step_label(log_file.name),
                        "file": log_file.name,
                        "rel_path": log_file.relative_to(root).as_posix(),
                    }
                )
        return steps


def _safe_module_id(raw_id: str) -> str:
    cleaned = raw_id.strip().removesuffix(".md")
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise HTTPException(status_code=400, detail=f"Invalid module_id: {raw_id!r}")
    return cleaned


def _validate_spec_markdown(root: Path, cfg: LocalCodeConfig, module_id: str, markdown: str) -> dict[str, Any]:
    errors: list[str] = []
    parsed_summary: dict[str, Any] | None = None
    try:
        spec = parse_module_spec_text(markdown, module_id=_safe_module_id(module_id))
        parsed_summary = {
            "module_id": spec.module_id,
            "title": spec.title,
            "goal": spec.goal,
            "files": [f.model_dump() for f in spec.files],
            "allowed_imports": spec.allowed_imports,
            "interfaces": spec.interfaces,
            "depends_on": spec.depends_on,
            "acceptance_criteria": spec.acceptance_criteria,
            "examples": spec.examples,
        }
        for pf in spec.files:
            try:
                resolve_in_jail(root, pf.path)
            except PathJailError as exc:
                errors.append(str(exc))

        sibling_imports: list[str] = []
        try:
            for _, sib in discover_module_specs(root):
                for pf in sib.production_files:
                    from localcode.import_validator import _file_to_module_names

                    sibling_imports.extend(_file_to_module_names(Path(pf.path), cfg.source_dirs))
        except ModuleSpecError:
            pass

        clean_imports: list[str] = []
        for entry in spec.allowed_imports:
            tok = entry.split("(")[0].strip()
            if tok and tok.lower() not in {"(none)", "none", "stdlib only"}:
                for p in tok.split(","):
                    if p.strip():
                        clean_imports.append(p.strip().split()[0])
        if clean_imports:
            imp_val = validate_planned_imports(
                clean_imports,
                root,
                allowed_imports=[*sibling_imports, "pytest"],
                config=cfg,
            )
            for v in imp_val.violations:
                errors.append(v.message)
    except (ModuleSpecError, HTTPException) as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        errors.append(detail)

    return {"valid": not errors, "errors": errors, "parsed": parsed_summary}


def _parse_host_header(raw_host: str) -> tuple[str, int | None]:
    host_val = raw_host.strip().lower()
    if not host_val:
        return "", None
    if host_val.startswith("["):
        end_idx = host_val.find("]")
        if end_idx == -1:
            return "", None
        hostname = host_val[1:end_idx]
        rest = host_val[end_idx + 1 :]
        if rest.startswith(":") and rest[1:].isdigit():
            return hostname, int(rest[1:])
        return hostname, None
    if ":" in host_val:
        h, p = host_val.rsplit(":", maxsplit=1)
        if p.isdigit():
            return h, int(p)
        return h, None
    return host_val, None


def create_app(
    initial_project_root: Path | None = None,
    *,
    desktop_mode: bool = False,
    auth_token: str | None = None,
    bound_port: int | None = None,
    client_factory: Callable[[LocalCodeConfig], Any] | None = None,
    lifespan: Callable[[FastAPI], AsyncIterator[None]] | None = None,
) -> FastAPI:
    """Create the offline FastAPI application for localcode ui / desktop backend."""
    effective_token = auth_token if auth_token is not None else (
        os.environ.get("LOCALCODE_UI_TOKEN", "").strip() or None
    )
    if desktop_mode and not effective_token:
        raise RuntimeError("LOCALCODE_UI_TOKEN must be set when desktop_mode=True.")

    state = _UIRuntime(
        initial_project_root,
        desktop_mode=desktop_mode,
        auth_token=effective_token,
        bound_port=bound_port,
        client_factory=client_factory,
    )
    fastapi_app = FastAPI(
        title="localcode local UI",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    fastapi_app.state.ui_runtime = state

    @fastapi_app.middleware("http")
    async def security_guard_middleware(request: Request, call_next: Any) -> Any:
        # 1. Validate Host header (strict loopback in desktop/token mode; allow TestClient in non-token mode)
        raw_host = request.headers.get("host", "")
        hostname, host_port = _parse_host_header(raw_host)
        allowed_hosts = set(ALLOWED_BIND_HOSTS)
        if state.auth_token is None and not state.desktop_mode:
            allowed_hosts.add("testserver")
        if hostname not in allowed_hosts:
            return JSONResponse(
                {"detail": f"Forbidden Host header: {raw_host!r}"},
                status_code=403,
            )

        # 2. Validate Origin and Sec-Fetch-Site (CORS is disabled; never allow external origins)
        fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
        if fetch_site == "cross-site":
            return JSONResponse({"detail": "Cross-site requests are forbidden."}, status_code=403)

        origin = request.headers.get("origin")
        if origin is not None:
            parsed_origin = urlparse(origin.strip())
            orig_host = (parsed_origin.hostname or "").lower()
            expected_port = state.bound_port or host_port
            if (
                parsed_origin.scheme not in {"http", "https"}
                or orig_host not in ALLOWED_BIND_HOSTS
                or (expected_port is not None and parsed_origin.port not in {None, expected_port})
            ):
                return JSONResponse(
                    {"detail": f"Forbidden Origin header: {origin!r}"},
                    status_code=403,
                )

        # 3. Require one-time token header on EVERY request when auth_token is configured
        if state.auth_token is not None:
            provided = request.headers.get("x-localcode-token", "")
            if not provided or not hmac.compare_digest(provided, state.auth_token):
                return JSONResponse(
                    {"detail": "Unauthorized: missing or invalid X-Localcode-Token header."},
                    status_code=401,
                )

        return await call_next(request)

    @fastapi_app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        log_dir = _LOCALCODE_REPO_ROOT / ".test_workspaces" / "logs"
        log_path = log_dir / "ui_errors.log"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            tb = traceback.format_exc()
            entry = (
                f"[{datetime.now(timezone.utc).isoformat()}] "
                f"{request.method} {request.url.path}\n{tb}\n{'-' * 60}\n"
            )
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(entry)
        except OSError:
            pass
        return JSONResponse(
            status_code=500,
            content={
                "detail": (
                    f"Internal error ({type(exc).__name__}): {exc}. "
                    f"Full traceback logged to {log_path}."
                )
            },
        )

    @fastapi_app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html_path = STATIC_DIR / "index.html"
        if not html_path.is_file():
            raise HTTPException(status_code=500, detail="UI HTML asset missing.")
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

    @fastapi_app.get("/app.js")
    def app_js() -> Response:
        js_path = STATIC_DIR / "app.js"
        if not js_path.is_file():
            raise HTTPException(status_code=500, detail="UI JS asset missing.")
        return Response(
            content=js_path.read_text(encoding="utf-8"),
            media_type="application/javascript; charset=utf-8",
        )

    @fastapi_app.get("/api/project")
    def get_project() -> dict[str, Any]:
        with state.lock:
            root = state.granted_root
        if root is None:
            return {
                "granted": False,
                "desktop_mode": state.desktop_mode,
                "project_root": None,
                "initialized": False,
                "is_git": False,
                "branch": "",
                "dirty": False,
                "sandbox": "docker" if state.desktop_mode else "none",
                "model": LocalCodeConfig().model,
                "num_ctx": LocalCodeConfig().num_ctx,
                "reviewer_enabled": False,
                "non_throwaway": False,
                "non_throwaway_reason": "",
                "spec_template": SPEC_TEMPLATE,
            }

        cfg = load_config(root)
        git_ok = is_git_repo(root)
        non_throwaway, nt_reason = check_non_throwaway_project(root)
        docker_ok, docker_detail = check_docker_daemon()
        image_name = resolve_docker_image(cfg, root)
        image_ok = docker_ok and docker_image_exists(image_name)
        run_blocked_reason = ""
        if state.desktop_mode:
            if cfg.sandbox != "docker":
                run_blocked_reason = (
                    "Docker sandbox is mandatory in desktop mode (set sandbox: docker in .agent/config.yaml)."
                )
            elif not docker_ok:
                run_blocked_reason = (
                    f"Docker sandbox is mandatory in desktop mode, but Docker is not running ({docker_detail})."
                )
            elif not image_ok:
                run_blocked_reason = (
                    f"Sandbox image '{image_name}' is not built yet. Click 'Build sandbox image' in the Ready? panel."
                )
        status_data = load_status(root)
        return {
            "granted": True,
            "desktop_mode": state.desktop_mode,
            "project_root": str(root),
            "initialized": (root / ".agent" / "config.yaml").is_file(),
            "is_git": git_ok,
            "branch": current_branch(root) if git_ok else "",
            "base_branch": str(status_data.get("base_branch", "")),
            "last_merge": status_data.get("last_merge"),
            "dirty": is_dirty(root) if git_ok else False,
            "sandbox": cfg.sandbox,
            "docker_ok": docker_ok,
            "docker_image": image_name,
            "docker_image_ok": image_ok,
            "docker_detail": docker_detail,
            "run_blocked_reason": run_blocked_reason,
            "model": cfg.model,
            "num_ctx": cfg.num_ctx,
            "reviewer_enabled": cfg.reviewer_enabled,
            "non_throwaway": non_throwaway,
            "non_throwaway_reason": nt_reason,
            "language": cfg.language,
            "supported_languages": [a.name for a in list_adapters(supported_only=True)],
            "language_options": [
                {
                    "name": a.name,
                    "display_name": a.display_name,
                    "experimental": bool(getattr(a, "experimental", False)),
                }
                for a in list_adapters(supported_only=True)
            ],
            "disabled_languages": list_disabled_adapters(),
            "spec_template": get_adapter(cfg.language).spec_template(),
        }

    @fastapi_app.post("/api/project/new")
    def create_new_project(req: NewProjectRequest) -> dict[str, Any]:
        import subprocess

        if not req.confirmed:
            raise HTTPException(
                status_code=400,
                detail="Explicit user confirmation is required before creating a new project folder.",
            )
        parent = validate_safe_project_folder(req.parent_dir)
        proj_name = req.name.strip()
        if not _SAFE_PROJECT_NAME_RE.match(proj_name) or proj_name in {".", ".."}:
            raise HTTPException(
                status_code=400,
                detail="Invalid project folder name (use letters, digits, '-', '_', or '.').",
            )
        new_proj = (parent / proj_name).resolve()
        if new_proj.parent != parent:
            raise HTTPException(status_code=400, detail="Project path escaped parent directory.")
        if new_proj.exists():
            raise HTTPException(status_code=409, detail=f"Folder already exists: {new_proj}")

        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Stop the running job before creating a new project.")

        new_proj.mkdir(parents=False, exist_ok=False)
        (new_proj / "src").mkdir()
        (new_proj / "tests").mkdir()
        (new_proj / "requirements.txt").write_text("# Project Python dependencies\n", encoding="utf-8")
        init_project(new_proj, add_gitignore=True, default_sandbox="docker")

        # Initialize local-only git repository
        subprocess.run(["git", "init"], cwd=str(new_proj), check=True, capture_output=True)
        for cfg_k, cfg_v in (("user.name", "LocalCode User"), ("user.email", "localcode@local")):
            chk = subprocess.run(["git", "config", "--get", cfg_k], cwd=str(new_proj), capture_output=True)
            if chk.returncode != 0:
                subprocess.run(["git", "config", cfg_k, cfg_v], cwd=str(new_proj), check=True, capture_output=True)
        subprocess.run(["git", "add", "-A"], cwd=str(new_proj), check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "credential.helper=", "-c", "push.default=nothing", "commit", "-m", "init project"],
            cwd=str(new_proj),
            check=True,
            capture_output=True,
        )

        with state.lock:
            state.granted_root = new_proj
            state.job = JobSnapshot()
        append_audit_event(new_proj, "project_create", folder=str(new_proj))
        append_audit_event(new_proj, "grant", folder=str(new_proj), desktop_mode=state.desktop_mode)
        return get_project()

    @fastapi_app.post("/api/sandbox/build")
    def build_sandbox_endpoint() -> dict[str, Any]:
        root = state.require_root()
        cfg = load_config(root)
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot build sandbox image while a job is running.")
        try:
            res = build_sandbox_image(root, cfg)
        except SandboxError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        append_audit_event(
            root,
            "command_run",
            action="sandbox_build",
            image=res.image_name,
            requirements_hash=res.requirements_hash,
        )
        return {
            "built": True,
            "image_name": res.image_name,
            "requirements_hash": res.requirements_hash,
            "health": get_health(probe=False),
        }

    @fastapi_app.post("/api/grant")
    def grant_folder(req: GrantRequest) -> dict[str, Any]:
        if not req.confirmed:
            raise HTTPException(
                status_code=400,
                detail="Explicit user confirmation is required before granting folder access.",
            )
        resolved = validate_safe_project_folder(req.path)
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot change granted folder while a job is running.")
            state.granted_root = resolved
        if req.init_if_missing and not (resolved / ".agent" / "config.yaml").is_file():
            init_project(
                resolved,
                add_gitignore=True,
                default_sandbox="docker" if state.desktop_mode else "none",
            )
        append_audit_event(resolved, "grant", folder=str(resolved), desktop_mode=state.desktop_mode)
        return get_project()

    @fastapi_app.post("/api/project/init")
    def init_granted_project(req: ProjectInitRequest) -> dict[str, Any]:
        import subprocess

        if not req.confirmed:
            raise HTTPException(
                status_code=400,
                detail="Explicit user confirmation is required before initializing an existing folder.",
            )
        root = state.require_root(req.project_root)
        init_project(
            root,
            add_gitignore=True,
            default_sandbox="docker" if state.desktop_mode else "none",
        )
        if req.init_git and not is_git_repo(root):
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
        append_audit_event(root, "project_init", folder=str(root), init_git=req.init_git)
        return get_project()

    @fastapi_app.post("/api/grant/revoke")
    def revoke_grant() -> dict[str, Any]:
        prev_root: Path | None
        with state.lock:
            if state.job.running:
                raise HTTPException(
                    status_code=409,
                    detail="Stop the running job before revoking folder access.",
                )
            prev_root = state.granted_root
            state.granted_root = None
            state.job = JobSnapshot()
        if prev_root is not None and prev_root.is_dir():
            append_audit_event(prev_root, "revoke", folder=str(prev_root))
        return {"granted": False, "revoked": True}

    @fastapi_app.get("/api/project/browse")
    def browse_dirs(dir: str = Query(default="")) -> dict[str, Any]:
        if state.desktop_mode:
            raise HTTPException(
                status_code=403,
                detail="Directory browsing is handled by the native folder picker in desktop mode.",
            )
        base = Path(dir).resolve() if dir.strip() else state.require_root()
        if not base.is_dir():
            raise HTTPException(status_code=400, detail=f"Not a directory: {base}")
        subdirs = []
        try:
            for entry in sorted(base.iterdir(), key=lambda p: p.name.lower()):
                if entry.is_dir() and not entry.name.startswith("."):
                    subdirs.append({"name": entry.name, "path": str(entry.resolve())})
        except OSError:
            pass
        return {
            "current": str(base),
            "parent": str(base.parent) if base.parent != base else "",
            "subdirs": subdirs[:80],
        }

    @fastapi_app.post("/api/project")
    def select_project(req: ProjectSelectRequest) -> dict[str, Any]:
        if state.desktop_mode:
            raise HTTPException(
                status_code=403,
                detail="Use /api/grant with explicit confirmation in desktop mode.",
            )
        candidate = Path(req.path).expanduser().resolve()
        if not candidate.is_dir():
            raise HTTPException(status_code=400, detail=f"Directory does not exist: {candidate}")
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot switch project while a job is running.")
            state.granted_root = candidate
        if req.init_if_missing and not (candidate / ".agent").is_dir():
            init_project(candidate, add_gitignore=True)
        return get_project()

    @fastapi_app.get("/api/health")
    def get_health(probe: bool = False) -> dict[str, Any]:
        from localcode import cli as cli_mod

        with state.lock:
            root = state.granted_root
        cfg = load_config(root) if root is not None else LocalCodeConfig(sandbox="docker" if state.desktop_mode else "none")

        def _fast_health_client(c: LocalCodeConfig) -> OllamaClient:
            import httpx

            return OllamaClient(
                c,
                max_http_retries=0,
                http_client=httpx.Client(
                    base_url=c.ollama_url.rstrip("/"),
                    timeout=httpx.Timeout(2.0, connect=1.0),
                ),
            )

        items, all_ok, gpu_pct = cli_mod.collect_health_report(
            cfg,
            skip_prompt=not probe,
            project_root=root,
            always_check_docker=True,
            client_factory=state.client_factory or (None if probe else _fast_health_client),
        )

        ollama_exposed = any(
            i.name == "OLLAMA_HOST (localhost only)" and i.status == "FAIL" for i in items
        )
        fix_map = {
            "Ollama server": "Start Ollama locally (`ollama serve`) so 127.0.0.1:11434 is reachable.",
            "Model installed": f"Pull the model once locally: `ollama pull {cfg.model}`.",
            "OLLAMA_HOST (localhost only)": "Set `OLLAMA_HOST=127.0.0.1:11434` and restart Ollama.",
            "Docker daemon": "Start Docker Desktop so isolated test containers can run.",
            "Docker sandbox image": "Click 'Build sandbox image' in the Ready? panel (or run `localcode sandbox build`).",
            "GPU allocation (/api/ps)": "Run Live Probe or close GPU-heavy apps if VRAM is split below 70%.",
        }
        enriched_checks: list[dict[str, Any]] = []
        missing_requirements: list[str] = []
        for i in items:
            fix = "" if i.status == "PASS" else fix_map.get(i.name, i.detail)
            enriched_checks.append(
                {"name": i.name, "status": i.status, "detail": i.detail, "fix": fix}
            )

        required_names = {
            "Ollama server",
            "Model installed",
            "OLLAMA_HOST (localhost only)",
            "Docker daemon",
            "Docker sandbox image",
        }
        if root is None:
            missing_requirements.append("Open or create a project folder first.")
        else:
            if state.desktop_mode and cfg.sandbox != "docker":
                missing_requirements.append("Set `sandbox: docker` in `.agent/config.yaml`.")
            for i in items:
                if i.name in required_names and i.status != "PASS":
                    missing_requirements.append(f"{i.name}: {fix_map.get(i.name, i.detail)}")

        return {
            "all_ok": all_ok,
            "ready_for_run": len(missing_requirements) == 0,
            "missing_requirements": missing_requirements,
            "gpu_percent": gpu_pct,
            "sandbox": cfg.sandbox,
            "ollama_exposed": ollama_exposed,
            "checks": enriched_checks,
        }

    @fastapi_app.get("/api/modules")
    def get_modules() -> dict[str, Any]:
        root = state.require_root()
        modules_dir = resolve_in_jail(root, ".agent/modules")
        status_modules = load_status(root).get("modules", {})
        items: list[dict[str, Any]] = []
        if modules_dir.is_dir():
            for path in sorted(modules_dir.glob("*.md"), key=_module_sort_key):
                mod_id = path.stem
                raw = path.read_text(encoding="utf-8")
                title = mod_id
                depends_on: list[str] = []
                parse_err = ""
                try:
                    parsed = parse_module_spec(path)
                    mod_id = parsed.module_id
                    title = parsed.title
                    depends_on = parsed.depends_on
                except ModuleSpecError as exc:
                    parse_err = str(exc)

                st = status_modules.get(mod_id, {})
                if not isinstance(st, dict):
                    st = {}
                items.append(
                    {
                        "module_id": mod_id,
                        "filename": path.name,
                        "title": title,
                        "depends_on": depends_on,
                        "status": str(st.get("status", "pending")),
                        "retry_count": int(st.get("retry_count", 0)),
                        "last_error": str(st.get("last_error", "") or parse_err),
                        "commit": str(st.get("commit", "")),
                        "branch": str(st.get("branch", "")),
                        "markdown": raw,
                        "parse_error": parse_err,
                    }
                )
        return {"modules": items}

    @fastapi_app.post("/api/specs/validate")
    def validate_spec_endpoint(req: SpecValidateRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        cfg = load_config(root)
        return _validate_spec_markdown(root, cfg, req.module_id, req.markdown)

    @fastapi_app.post("/api/specs")
    def save_spec(req: SpecSaveRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        cfg = load_config(root)
        safe_id = _safe_module_id(req.module_id)
        validation = _validate_spec_markdown(root, cfg, safe_id, req.markdown)
        if not validation["valid"]:
            raise HTTPException(
                status_code=400,
                detail="Spec validation failed: " + "; ".join(validation["errors"]),
            )
        spec_path = resolve_in_jail(root, f".agent/modules/{safe_id}.md")
        spec_path.parent.mkdir(parents=True, exist_ok=True)
        normalized = req.markdown.rstrip() + "\n"
        spec_path.write_text(normalized, encoding="utf-8")
        append_audit_event(
            root,
            "file_write",
            path=spec_path.relative_to(root).as_posix(),
            mode="spec_save",
        )

        st = load_status(root).get("modules", {})
        if safe_id not in st:
            prod_files = [
                f["path"]
                for f in (validation["parsed"] or {}).get("files", [])
                if f.get("action") in {"create", "edit"}
            ]
            update_module_status(root, safe_id, "pending", files=prod_files)
        return {"saved": spec_path.relative_to(root).as_posix(), "module_id": safe_id}

    @fastapi_app.delete("/api/specs/{module_id}")
    def delete_spec(module_id: str) -> dict[str, Any]:
        root = state.require_root()
        safe_id = _safe_module_id(module_id)
        spec_path = resolve_in_jail(root, f".agent/modules/{safe_id}.md")
        if not spec_path.is_file():
            raise HTTPException(status_code=404, detail=f"Module spec {safe_id} not found.")
        rel = spec_path.relative_to(root).as_posix()
        spec_path.unlink()
        append_audit_event(root, "file_delete", path=rel, mode="spec_delete")
        return {"deleted": safe_id}

    @fastapi_app.post("/api/chat/ask")
    def ask_project_endpoint(req: AskRequest) -> dict[str, Any]:
        """Strictly read-only Q&A answered by the local model from context_map.json and selected files."""
        root = state.require_root(req.project_root)
        cfg = load_config(root)

        ctx_map = load_context_map(root)
        sigs_text = format_signatures_for_prompt(ctx_map) if ctx_map else "(no symbols indexed yet)"

        file_snippets: list[str] = []
        included_files: list[str] = []
        for raw_rel in req.files[:8]:
            rel_clean = raw_rel.strip()
            if not rel_clean:
                continue
            try:
                resolved = resolve_in_jail(root, rel_clean)
            except PathJailError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if resolved.is_file():
                rel_posix = resolved.relative_to(root).as_posix()
                included_files.append(rel_posix)
                file_snippets.append(
                    f"### {rel_posix}\n```\n{resolved.read_text(encoding='utf-8', errors='replace')[:8000]}\n```"
                )

        system_prompt = (
            "You are a read-only local coding assistant answering questions about the user's project. "
            "Use ONLY the provided context map signatures and selected file excerpts. "
            "Never modify files, run commands, or fabricate files not shown."
        )
        sections = [
            ContextSection(priority=PRIORITY_SYSTEM, name="SYSTEM", content=system_prompt, trimmable=False),
            ContextSection(priority=PRIORITY_MODULE_SPEC, name="QUESTION", content=req.question.strip(), trimmable=False),
            ContextSection(
                priority=PRIORITY_TARGET_FILES,
                name="SELECTED_FILES",
                content="\n\n".join(file_snippets) or "(none selected)",
            ),
            ContextSection(priority=PRIORITY_SIGNATURES, name="CONTEXT_MAP", content=sigs_text),
            ContextSection(priority=PRIORITY_FILE_TREE, name="PROJECT", content=f"project_root={root.name}"),
        ]
        packed_ctx = pack_context(sections, max_tokens=prompt_budget_for_ctx(cfg.num_ctx))
        packed = packed_ctx.text
        total_tokens = packed_ctx.total_tokens

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for turn in req.history[-6:]:
            role = str(turn.get("role", "")).strip()
            content = str(turn.get("content", "")).strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content[:2000]})
        messages.append({"role": "user", "content": packed})

        try:
            with state.open_client(cfg) as client:
                answer = client.chat(
                    messages,
                    temperature=0.2,
                    num_ctx=cfg.num_ctx,
                    num_predict=min(cfg.num_predict_coder, 768),
                )
        except OllamaError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        return {
            "answer": answer,
            "files_used": included_files,
            "prompt_tokens": total_tokens,
            "read_only": True,
        }

    @fastapi_app.post("/api/plan")
    def draft_plan(req: PlanDraftRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        cfg = load_config(root)
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="One running job at a time.")
        try:
            with state.open_client(cfg) as client:
                plan = plan_feature(
                    root,
                    req.feature,
                    client=client,
                    app_config=cfg,
                    confirm_dirty=(lambda _r: True) if req.yes_dirty else (lambda _r: False),
                )
        except DirtyWorkingTreeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (PlanValidationError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        dep_warns = detect_missing_plan_dependencies(plan.modules)
        return {
            "modules": [
                {
                    **mod.model_dump(),
                    "warning": AI_DRAFT_WARNING,
                    "dependency_warnings": dep_warns.get(mod.id, []),
                }
                for mod in plan.modules
            ],
            "dependency_warnings": dep_warns,
            "warning": AI_DRAFT_WARNING,
        }

    @fastapi_app.post("/api/plan/validate")
    def validate_plan_draft(payload: PlanModulesPayload) -> dict[str, Any]:
        root = state.require_root(payload.project_root)
        cfg = load_config(root)
        plan = FeaturePlan(modules=payload.modules)
        res = validate_feature_plan(plan, root, cfg)
        return {
            "valid": res.valid,
            "errors": res.errors,
            "missing_dependencies": res.missing_dependencies,
            "dependency_warnings": res.dependency_warnings,
        }

    @fastapi_app.post("/api/plan/approve")
    def approve_plan(payload: PlanModulesPayload) -> dict[str, Any]:
        root = state.require_root(payload.project_root)
        cfg = load_config(root)
        plan = FeaturePlan(modules=payload.modules)
        val = validate_feature_plan(plan, root, cfg)
        if not val.valid:
            raise HTTPException(
                status_code=400,
                detail="Cannot approve invalid plan: " + "; ".join(val.errors),
            )
        if val.dependency_warnings and not payload.confirm_dependency_warnings:
            summary = "; ".join(
                f"{mid}: {', '.join(msgs)}" for mid, msgs in val.dependency_warnings.items()
            )
            raise HTTPException(
                status_code=400,
                detail=f"Dependency warning: {summary}. Fix Depends on or confirm approval.",
            )
        written = write_approved_plan(root, plan)
        for mod in plan.modules:
            if mod.id not in load_status(root).get("modules", {}):
                update_module_status(
                    root,
                    mod.id,
                    "pending",
                    files=[f.path for f in mod.files if f.action in {"create", "edit"}],
                )
        return {
            "written": [p.relative_to(root).as_posix() for p in written],
            "previews": {mod.id: render_module_spec_markdown(mod) for mod in plan.modules},
        }

    def _start_run_job(req: RunModuleRequest, *, run_all: bool) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        cfg = load_config(root)

        if state.desktop_mode:
            if cfg.sandbox != "docker":
                raise HTTPException(
                    status_code=400,
                    detail="Docker sandbox is mandatory in desktop mode (sandbox: none is not allowed).",
                )
            docker_ok, docker_detail = check_docker_daemon()
            if not docker_ok:
                raise HTTPException(
                    status_code=503,
                    detail=f"Docker sandbox is mandatory in desktop mode, but Docker daemon is not running: {docker_detail}",
                )
            image_name = resolve_docker_image(cfg, root)
            if not docker_image_exists(image_name):
                raise HTTPException(
                    status_code=400,
                    detail=f"Docker sandbox image '{image_name}' is not built yet. Click 'Build sandbox image' in Ready? panel.",
                )

        if not (root / ".agent").is_dir():
            raise HTTPException(status_code=400, detail="Project is not initialized (.agent/ missing).")

        if not run_all:
            if not req.module_id:
                raise HTTPException(status_code=400, detail="module_id is required.")
            try:
                spec_path = find_module_spec(root, req.module_id)
                spec = parse_module_spec(spec_path)
            except ModuleSpecError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            discovered_ids = {s.module_id for _, s in discover_module_specs(root)}
            ok_deps, _, block_reason = check_dependencies_passing(root, spec, discovered_ids)
            if not ok_deps:
                update_module_status(root, spec.module_id, "blocked", last_error=block_reason)
                raise HTTPException(status_code=400, detail=block_reason)
        else:
            spec = None
            try:
                specs = discover_module_specs(root)
            except ModuleSpecError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not specs:
                raise HTTPException(status_code=400, detail="No module specs found in .agent/modules/.")

        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="One running job at a time.")
            effective_run = req.run_name or datetime.now(timezone.utc).strftime("ui-%Y%m%d-%H%M%S")
            job_id = uuid.uuid4().hex[:10]
            state.stop_event.clear()
            state.job = JobSnapshot(
                job_id=job_id,
                running=True,
                mode="run_all" if run_all else "run_single",
                run_name=effective_run,
                current_module="" if run_all else spec.module_id,  # type: ignore[union-attr]
                status="running",
                started_at=datetime.now(timezone.utc).isoformat(),
            )

        def _worker() -> None:
            try:
                def _on_event(msg: str) -> None:
                    with state.lock:
                        state.job.events.append(msg)
                        if msg.startswith("Running module "):
                            state.job.current_module = msg[len("Running module ") :].rstrip(".")

                with state.open_client(cfg) as raw_client:
                    proxy = _StoppableClientProxy(raw_client, state.stop_event)
                    dirty_cb = (lambda _r: True) if req.yes_dirty else (lambda _r: False)
                    write_cb = (lambda _r: True) if req.confirm_writes else (lambda _r: False)
                    if run_all:
                        multi = run_all_modules(
                            root,
                            client=proxy,
                            app_config=cfg,
                            run_name=effective_run,
                            confirm_callback=write_cb,
                            confirm_dirty=dirty_cb,
                            event_callback=_on_event,
                        )
                        outcomes = [
                            {
                                "module_id": o.module_id,
                                "status": o.status,
                                "skipped": o.skipped,
                                "retry_count": o.retry_count,
                                "report": o.report,
                                "commit_sha": o.commit_sha,
                            }
                            for o in multi.outcomes
                        ]
                        final_status = "passing" if multi.all_passed else "failed"
                    else:
                        final_state = run_module(
                            root,
                            spec,  # type: ignore[arg-type]
                            client=proxy,
                            app_config=cfg,
                            run_name=effective_run,
                            confirm_callback=write_cb,
                            confirm_dirty=dirty_cb,
                        )
                        outcomes = [
                            {
                                "module_id": spec.module_id,  # type: ignore[union-attr]
                                "status": final_state["status"],
                                "skipped": False,
                                "retry_count": final_state["retry_count"],
                                "report": final_state.get("report", ""),
                                "commit_sha": final_state.get("commit_sha", ""),
                            }
                        ]
                        final_status = str(final_state["status"])

                with state.lock:
                    state.job.outcomes = outcomes
                    state.job.status = "stopped" if state.stop_event.is_set() else final_status
            except (DirtyWorkingTreeError, GitError, ModuleSpecError, OllamaError, Exception) as exc:
                with state.lock:
                    state.job.error = str(exc)
                    state.job.status = "stopped" if state.stop_event.is_set() else "error"
                    state.job.events.append(f"Error: {exc}")
            finally:
                with state.lock:
                    state.job.running = False
                    state.job.finished_at = datetime.now(timezone.utc).isoformat()

        t = threading.Thread(target=_worker, daemon=True)
        with state.lock:
            state.worker = t
        t.start()
        return {"job_id": job_id, "run_name": effective_run, "status": "running"}

    @fastapi_app.post("/api/run")
    def run_single_endpoint(req: RunModuleRequest) -> dict[str, Any]:
        return _start_run_job(req, run_all=False)

    @fastapi_app.post("/api/run/all")
    def run_all_endpoint(req: RunModuleRequest) -> dict[str, Any]:
        return _start_run_job(req, run_all=True)

    @fastapi_app.post("/api/run/stop")
    def stop_job() -> dict[str, Any]:
        with state.lock:
            if not state.job.running:
                return {"stopped": False, "detail": "No job is running."}
            state.stop_event.set()
            state.job.events.append("Stop requested by user.")
            return {"stopped": True, "job_id": state.job.job_id}

    @fastapi_app.get("/api/job")
    def get_job() -> dict[str, Any]:
        with state.lock:
            root = state.granted_root
            j = state.job
            run_name = j.run_name
            snapshot = {
                "job_id": j.job_id,
                "running": j.running,
                "mode": j.mode,
                "run_name": j.run_name,
                "current_module": j.current_module,
                "status": j.status,
                "error": j.error,
                "events": list(j.events),
                "outcomes": list(j.outcomes),
                "started_at": j.started_at,
                "finished_at": j.finished_at,
            }
        snapshot["steps"] = state.collect_log_steps(root, run_name)
        return snapshot

    @fastapi_app.post("/api/run/undo")
    def undo_last_run(req: ResetRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot undo while a job is running.")
        if not is_git_repo(root):
            raise HTTPException(status_code=400, detail="Project is not a git repository.")
        branch = current_branch(root)
        if not branch.startswith("agent/"):
            raise HTTPException(
                status_code=400,
                detail=f"Refused undo on non-agent branch {branch!r}.",
            )
        st = load_status(root).get("modules", {}).get(req.module_id, {})
        snap = str(st.get("snapshot_commit", "") if isinstance(st, dict) else "").strip()
        if not snap:
            raise HTTPException(
                status_code=404,
                detail=f"No pre-run snapshot commit recorded for {req.module_id}.",
            )
        dirty_paths = list_dirty_paths(root)
        if not req.confirm:
            return {
                "module_id": req.module_id,
                "confirmed": False,
                "branch": branch,
                "target_commit": snap,
                "dirty_paths": dirty_paths,
            }
        restored = rollback_to_commit(root, snap, clean_untracked=True)
        append_audit_event(
            root,
            "rollback",
            module_id=req.module_id,
            branch=branch,
            target_commit=restored,
        )
        return {
            "module_id": req.module_id,
            "confirmed": True,
            "branch": branch,
            "target_commit": snap,
            "restored_commit": restored,
            "dirty_paths": dirty_paths,
        }

    @fastapi_app.post("/api/reset")
    def reset_endpoint(req: ResetRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot reset while a job is running.")
        cfg = load_config(root)
        try:
            res = reset_module(
                root,
                req.module_id,
                confirm_callback=(lambda _m: bool(req.confirm)),
                app_config=cfg,
            )
        except (GitError, ModuleSpecError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "module_id": res.module_id,
            "confirmed": res.confirmed,
            "branch": res.branch,
            "target_commit": res.target_commit,
            "restored_commit": res.restored_commit,
            "reset_modules": res.reset_modules,
            "dirty_paths": res.dirty_paths,
        }

    @fastapi_app.get("/api/merge/preview")
    def merge_preview_endpoint(base_branch: str | None = None) -> dict[str, Any]:
        root = state.require_root()
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Stop running job before reviewing merge.")
        try:
            preview = preview_accept_diff(root, target_branch=base_branch)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        statuses = load_status(root).get("modules", {})
        has_passing = any(
            isinstance(v, dict) and v.get("status") == "passing" for v in statuses.values()
        )
        return {**preview, "has_passing": has_passing}

    @fastapi_app.post("/api/merge")
    def accept_merge_endpoint(req: MergeRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        if not req.confirm:
            raise HTTPException(
                status_code=400,
                detail="Explicit user confirmation is required before merging the agent/ branch.",
            )
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot merge while a job is running.")
        statuses = load_status(root).get("modules", {})
        if not any(isinstance(v, dict) and v.get("status") == "passing" for v in statuses.values()):
            raise HTTPException(
                status_code=400,
                detail="At least one module run must be passing before accepting changes.",
            )
        try:
            res = accept_agent_branch(root, target_branch=req.base_branch)
        except (DirtyWorkingTreeError, GitError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        update_status_meta(root, last_merge=res)
        return res

    @fastapi_app.post("/api/merge/undo")
    def undo_merge_endpoint(req: MergeUndoRequest) -> dict[str, Any]:
        root = state.require_root(req.project_root)
        if not req.confirm:
            raise HTTPException(
                status_code=400,
                detail="Explicit user confirmation is required to undo an accepted merge.",
            )
        with state.lock:
            if state.job.running:
                raise HTTPException(status_code=409, detail="Cannot undo merge while a job is running.")
        try:
            res = undo_accepted_merge(root, req.safety_tag, base_branch=req.base_branch)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        update_status_meta(root, last_merge=None)
        return res

    @fastapi_app.get("/api/audit")
    def get_audit(limit: int = Query(default=200, ge=1, le=1000)) -> dict[str, Any]:
        root = state.require_root()
        return {"events": read_audit_events(root, limit=limit)}

    @fastapi_app.get("/api/results")
    def get_results(module_id: str | None = None, file: str | None = None) -> dict[str, Any]:
        root = state.require_root()
        cfg = load_config(root)
        excluded = set(cfg.exclude)

        generated_files: list[str] = []
        for folder in [*cfg.source_dirs, *cfg.test_dirs]:
            base = root / folder
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(root)
                if any(part in excluded for part in rel.parts):
                    continue
                generated_files.append(rel.as_posix())

        selected_file_content = ""
        selected_file_path = ""
        if file:
            try:
                resolved = resolve_in_jail(root, file)
                if resolved.is_file():
                    selected_file_path = resolved.relative_to(root).as_posix()
                    selected_file_content = resolved.read_text(encoding="utf-8", errors="replace")[:50000]
            except PathJailError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        elif generated_files:
            resolved = resolve_in_jail(root, generated_files[0])
            selected_file_path = generated_files[0]
            selected_file_content = resolved.read_text(encoding="utf-8", errors="replace")[:50000]

        logs: list[dict[str, str]] = []
        latest_test_output = ""
        logs_root = root / ".agent" / "logs"
        if logs_root.is_dir():
            run_dirs = sorted((p for p in logs_root.iterdir() if p.is_dir()), reverse=True)
            for run_dir in run_dirs[:3]:
                mod_dirs = sorted(p for p in run_dir.iterdir() if p.is_dir())
                for md in mod_dirs:
                    if module_id and md.name != module_id:
                        continue
                    for lf in sorted(md.glob("*.txt")):
                        text = lf.read_text(encoding="utf-8", errors="replace")[:20000]
                        logs.append(
                            {
                                "run": run_dir.name,
                                "module_id": md.name,
                                "step_file": lf.name,
                                "content": text,
                            }
                        )
                        if "_test_run" in lf.name and not latest_test_output:
                            latest_test_output = text
                if logs:
                    break

        git_diff_text = get_git_diff(root) if is_git_repo(root) else ""
        dirty_list = list_dirty_paths(root) if is_git_repo(root) else []

        return {
            "files": generated_files,
            "selected_file": selected_file_path,
            "selected_content": selected_file_content,
            "git_diff": git_diff_text,
            "git_dirty": dirty_list,
            "latest_test_output": latest_test_output,
            "logs": logs,
            "audit_events": read_audit_events(root),
            "status": load_status(root),
        }

    return fastapi_app


def start_ui_server(
    project_root: Path | None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    desktop_mode: bool = False,
) -> None:
    """Start Uvicorn serving localcode ui strictly on loopback 127.0.0.1."""
    if host not in ALLOWED_BIND_HOSTS:
        raise ValueError(
            f"Refusing non-local UI bind host {host!r}; localcode ui may only bind to 127.0.0.1."
        )

    is_desktop = desktop_mode or os.environ.get("LOCALCODE_DESKTOP_MODE", "") == "1"
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    actual_port = int(sock.getsockname()[1])

    class _AnnouncingServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets=sockets)
            if self.started:
                print(f"LOCALCODE_UI_URL=http://{host}:{actual_port}", flush=True)

    fastapi_app = create_app(
        project_root,
        desktop_mode=is_desktop,
        bound_port=actual_port,
    )
    config = uvicorn.Config(fastapi_app, host=host, port=actual_port, log_level="warning")
    server = _AnnouncingServer(config)
    try:
        server.run(sockets=[sock])
    finally:
        try:
            sock.close()
        except OSError:
            pass
