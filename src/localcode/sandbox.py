"""Optional Phase 5b Docker sandbox builder, inspector, and container command wrapper."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from localcode.config import LocalCodeConfig
from localcode.workspace import resolve_in_jail

CONTAINER_WORKDIR = "/app"
_DOCKER_TAG_RE = re.compile(r"[^a-z0-9-]+")


class SandboxError(RuntimeError):
    """Raised when Docker sandbox build or execution setup fails."""


@dataclass(frozen=True)
class SandboxBuildResult:
    """Result of building the project-scoped Docker sandbox image."""

    image_name: str
    dockerfile_path: Path
    requirements_hash: str
    hash_file_path: Path


def default_docker_image_name(project_root: Path) -> str:
    """Derive a per-project Docker image tag from the project directory name."""
    raw = project_root.resolve().name.lower()
    cleaned = _DOCKER_TAG_RE.sub("-", raw).strip("-.")
    suffix = cleaned or "project"
    return f"localcode-{suffix}"


def resolve_docker_image(config: LocalCodeConfig, project_root: Path) -> str:
    """Return configured docker_image or derive one from project_root."""
    configured = config.docker_image.strip()
    return configured if configured else default_docker_image_name(project_root)


def compute_requirements_hash(project_root: Path) -> str:
    """Return SHA-256 hex digest of requirements.txt (or 'none' sentinel if absent)."""
    req_path = resolve_in_jail(project_root, "requirements.txt")
    if not req_path.is_file():
        return "none"
    return hashlib.sha256(req_path.read_bytes()).hexdigest()


def check_rebuild_needed(project_root: Path, image_name: str) -> tuple[bool, str]:
    """Check whether requirements.txt or image target changed since last sandbox build."""
    hash_path = resolve_in_jail(project_root, ".agent/sandbox/requirements.sha256")
    current_hash = compute_requirements_hash(project_root)
    if not hash_path.is_file():
        return (
            True,
            f"No requirements hash recorded for '{image_name}'. Run `localcode sandbox build`.",
        )

    try:
        meta = json.loads(hash_path.read_text(encoding="utf-8"))
        saved_hash = str(meta.get("requirements_sha256", ""))
        saved_image = str(meta.get("image_name", ""))
    except (OSError, ValueError, AttributeError):
        return True, "Corrupt sandbox hash metadata. Run `localcode sandbox build`."

    if saved_image and saved_image != image_name:
        return (
            True,
            f"Configured image '{image_name}' differs from last built '{saved_image}'. "
            "Run `localcode sandbox build`.",
        )
    if saved_hash != current_hash:
        return (
            True,
            "requirements.txt changed since the last sandbox build. Run `localcode sandbox build`.",
        )
    return False, f"requirements.txt hash matches ({current_hash[:12]})"


def generate_dockerfile(project_root: Path) -> str:
    """Return Dockerfile contents matching section 10.1 (handling projects without requirements.txt)."""
    req_path = resolve_in_jail(project_root, "requirements.txt")
    if req_path.is_file():
        return (
            "FROM python:3.11-slim\n"
            "WORKDIR /app\n"
            "COPY requirements.txt .\n"
            "RUN pip install --no-cache-dir -r requirements.txt pytest\n"
        )
    return (
        "FROM python:3.11-slim\n"
        "WORKDIR /app\n"
        "RUN pip install --no-cache-dir pytest\n"
    )


def _run_docker(args: Sequence[str], *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        timeout=timeout,
    )


def check_docker_daemon(*, timeout: float = 10.0) -> tuple[bool, str]:
    """Verify Docker CLI and daemon reachability."""
    try:
        res = _run_docker(["info", "--format", "{{.ServerVersion}}"], timeout=timeout)
    except OSError as exc:
        return False, f"Docker CLI not available: {exc}"
    except subprocess.TimeoutExpired:
        return False, "Docker daemon timed out responding to `docker info`."

    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"exit code {res.returncode}"
        return False, f"Docker daemon not reachable: {detail}"
    version = res.stdout.strip() or "running"
    return True, f"Docker daemon reachable (server v{version})"


def docker_image_exists(image_name: str, *, timeout: float = 10.0) -> bool:
    """Return True if the specified Docker image exists locally."""
    try:
        res = _run_docker(["image", "inspect", image_name], timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0


def build_sandbox_image(
    project_root: Path,
    config: LocalCodeConfig,
    *,
    timeout: float = 600.0,
) -> SandboxBuildResult:
    """Generate .agent/sandbox/Dockerfile, run docker build, and save requirements hash."""
    root = project_root.resolve()
    ok, daemon_msg = check_docker_daemon()
    if not ok:
        raise SandboxError(daemon_msg)

    image_name = resolve_docker_image(config, root)
    dockerfile_path = resolve_in_jail(root, ".agent/sandbox/Dockerfile")
    dockerfile_path.parent.mkdir(parents=True, exist_ok=True)
    dockerfile_path.write_text(generate_dockerfile(root), encoding="utf-8")

    try:
        rel_dockerfile = dockerfile_path.relative_to(root).as_posix()
        res = subprocess.run(
            ["docker", "build", "-t", image_name, "-f", rel_dockerfile, str(root)],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxError(f"docker build failed: {exc}") from exc

    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"exit code {res.returncode}"
        raise SandboxError(f"docker build -t {image_name} failed:\n{detail}")

    req_hash = compute_requirements_hash(root)
    hash_path = resolve_in_jail(root, ".agent/sandbox/requirements.sha256")
    hash_payload = {
        "image_name": image_name,
        "requirements_sha256": req_hash,
    }
    hash_path.write_text(json.dumps(hash_payload, indent=2) + "\n", encoding="utf-8")

    return SandboxBuildResult(
        image_name=image_name,
        dockerfile_path=dockerfile_path,
        requirements_hash=req_hash,
        hash_file_path=hash_path,
    )


def make_container_name(prefix: str = "localcode") -> str:
    """Return a unique container name safe for concurrent/sequential runs."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def container_exists(container_name: str, *, timeout: float = 10.0) -> bool:
    """Return True if a container with container_name exists (running or stopped)."""
    try:
        res = _run_docker(
            ["ps", "-a", "--filter", f"name=^{container_name}$", "--format", "{{.Names}}"],
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if res.returncode != 0:
        return False
    return container_name in [line.strip() for line in res.stdout.splitlines() if line.strip()]


def kill_and_remove_container(container_name: str, *, timeout: float = 10.0) -> bool:
    """Force-kill and remove container_name; return True once confirmed absent."""
    if not container_name:
        return True
    try:
        _run_docker(["kill", container_name], timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        if container_exists(container_name, timeout=timeout):
            _run_docker(["rm", "-f", container_name], timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return not container_exists(container_name, timeout=timeout)


def build_container_pythonpath(source_dirs: Sequence[str]) -> str:
    """Compute POSIX PYTHONPATH inside /app combining /app and configured source_dirs."""
    parts = [CONTAINER_WORKDIR]
    for src_dir in source_dirs:
        cleaned = src_dir.strip().strip("/\\").replace("\\", "/")
        if cleaned:
            candidate = f"{CONTAINER_WORKDIR}/{cleaned}"
            if candidate not in parts:
                parts.append(candidate)
    return ":".join(parts)


def build_docker_run_args(
    config: LocalCodeConfig,
    project_root: Path,
    inner_args: Sequence[str],
    *,
    container_name: str,
) -> list[str]:
    """Wrap inner test command as a hardened docker run argument list (never shell=True)."""
    root = project_root.resolve()
    image_name = resolve_docker_image(config, root)
    cpus_str = (
        str(int(config.docker_cpus))
        if float(config.docker_cpus).is_integer()
        else str(config.docker_cpus)
    )
    pythonpath = build_container_pythonpath(config.source_dirs)
    args = [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name,
        "--network",
        config.docker_network,
        "--memory",
        config.docker_memory,
        "--cpus",
        cpus_str,
        "--pids-limit",
        "256",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "-e",
        f"PYTHONPATH={pythonpath}",
        "-v",
        f"{root}:{CONTAINER_WORKDIR}",
    ]

    git_path = root / ".git"
    if git_path.exists():
        args.extend(["-v", f"{git_path.resolve()}:{CONTAINER_WORKDIR}/.git:ro"])

    agent_dir = root / ".agent"
    if agent_dir.is_dir():
        sandbox_tmp = agent_dir / "sandbox" / "tmp"
        sandbox_tmp.mkdir(parents=True, exist_ok=True)
        args.extend(["-v", f"{agent_dir.resolve()}:{CONTAINER_WORKDIR}/.agent:ro"])
        args.extend(["-v", f"{sandbox_tmp.resolve()}:{CONTAINER_WORKDIR}/.agent/sandbox/tmp"])

    args.extend(["-w", CONTAINER_WORKDIR, image_name, *inner_args])
    return args


def check_non_throwaway_project(project_root: Path) -> tuple[bool, str]:
    """Return (is_non_throwaway, reason) when a project looks real rather than scratch/throwaway."""
    import tempfile

    from localcode.git_ops import get_commit_count, has_git_remote, is_git_repo

    root = project_root.resolve()
    name_lower = root.name.lower()
    if any(tok in name_lower for tok in ("throwaway", "scratch", "sandbox_test")):
        return False, ""

    temp_base = Path(tempfile.gettempdir()).resolve()
    if root.is_relative_to(temp_base):
        return False, ""

    if is_git_repo(root):
        if has_git_remote(root):
            return True, "project has configured git remote(s)"
        if get_commit_count(root) > 1:
            return True, "project has multiple git commits"

    # Existing non-empty project codebase indicators (source dirs with code files or manifest)
    for manifest in ("pyproject.toml", "requirements.txt", "package.json", "pom.xml"):
        if (root / manifest).is_file():
            return True, f"project contains {manifest}"
    src_dir = root / "src"
    if src_dir.is_dir() and any(src_dir.rglob("*.py")):
        return True, "project contains existing source files in src/"

    return False, ""
