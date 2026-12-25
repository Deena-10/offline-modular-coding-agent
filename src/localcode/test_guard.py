"""Project-confined temporary workspace helpers, path guards, and Docker teardown."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TEST_WORKSPACES_DIRNAME = ".test_workspaces"
TEST_WORKSPACES_ROOT = REPO_ROOT / TEST_WORKSPACES_DIRNAME


class UnsafeWorkspacePathError(ValueError):
    """Raised when a test/benchmark helper tries to create or delete outside D:\\Local Code Agent."""


def _is_within(child: Path, parent: Path) -> bool:
    """Case-aware Windows/POSIX containment check on resolved Paths."""
    c_str = os.path.normcase(str(child))
    p_str = os.path.normcase(str(parent))
    if os.name == "nt":
        return Path(c_str).is_relative_to(Path(p_str))
    return child.is_relative_to(parent)


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def assert_inside_project_repo(
    path: str | Path,
    *,
    repo_root: Path | None = None,
    require_test_workspaces: bool = False,
    allow_container_root: bool = False,
) -> Path:
    """Resolve *path* and fail fast if it escapes the project repository (or .test_workspaces)."""
    root = (repo_root or REPO_ROOT).resolve()
    ws_root = (root / TEST_WORKSPACES_DIRNAME).resolve()
    target = Path(path).resolve()

    if not _is_within(target, root):
        raise UnsafeWorkspacePathError(
            f"Refusing path outside {root}: {target}"
        )

    if _same_path(target, root) and not allow_container_root:
        raise UnsafeWorkspacePathError(
            f"Refusing operation directly on repository root: {root}"
        )

    if require_test_workspaces:
        if not _is_within(target, ws_root):
            raise UnsafeWorkspacePathError(
                f"Refusing path outside {ws_root}: {target}"
            )
        if _same_path(target, ws_root) and not allow_container_root:
            raise UnsafeWorkspacePathError(
                f"Refusing operation directly on {ws_root}"
            )

    return target


def _handle_readonly_remove_onerror(func, path: str, _exc_info) -> None:
    """Clear read-only attributes (Python <=3.11) and retry removal."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    func(path)


def _handle_readonly_remove_onexc(func, path: str, _exc: BaseException) -> None:
    """Clear read-only attributes (Python >=3.12) and retry removal."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    func(path)


def safe_make_workspace(
    prefix: str = "ws_",
    *,
    repo_root: Path | None = None,
    base_dir: str | Path | None = None,
) -> Path:
    """Create a temporary workspace strictly inside <repo_root>/.test_workspaces/."""
    root = (repo_root or REPO_ROOT).resolve()
    ws_root = (root / TEST_WORKSPACES_DIRNAME).resolve()

    target_parent = ws_root if base_dir is None else Path(base_dir)
    validated_parent = assert_inside_project_repo(
        target_parent,
        repo_root=root,
        require_test_workspaces=True,
        allow_container_root=True,
    )
    validated_parent.mkdir(parents=True, exist_ok=True)

    created = Path(tempfile.mkdtemp(prefix=prefix, dir=str(validated_parent))).resolve()
    return assert_inside_project_repo(
        created,
        repo_root=root,
        require_test_workspaces=True,
    )


def safe_rmtree(path: str | Path, *, repo_root: Path | None = None) -> None:
    """Safely delete a temporary workspace strictly inside .test_workspaces/ (handles read-only .git files)."""
    target = assert_inside_project_repo(
        path,
        repo_root=repo_root,
        require_test_workspaces=True,
        allow_container_root=False,
    )
    if not target.exists():
        return
    if target.is_file() or target.is_symlink():
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        target.unlink(missing_ok=True)
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=_handle_readonly_remove_onexc)
    else:
        shutil.rmtree(target, onerror=_handle_readonly_remove_onerror)


def cleanup_stale_workspaces(
    *,
    repo_root: Path | None = None,
    skip_names: Iterable[str] = ("pytest",),
    prefixes: tuple[str, ...] | None = None,
) -> list[Path]:
    """Remove stale leftover folders/files in <repo_root>/.test_workspaces/ from prior crashed runs."""
    root = (repo_root or REPO_ROOT).resolve()
    ws_root = (root / TEST_WORKSPACES_DIRNAME).resolve()
    if not ws_root.exists():
        ws_root.mkdir(parents=True, exist_ok=True)
        return []

    skip_set = {name.lower() for name in skip_names}
    removed: list[Path] = []
    for entry in list(ws_root.iterdir()):
        if entry.name.lower() in skip_set:
            continue
        if prefixes is not None and not any(entry.name.startswith(p) for p in prefixes):
            continue
        safe_rmtree(entry, repo_root=root)
        removed.append(entry)
    return removed


def list_localcode_docker_containers() -> list[str]:
    """Return existing Docker container names starting with 'localcode-'."""
    try:
        res = subprocess.run(
            ["docker", "ps", "-a", "--filter", "name=^/localcode-", "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if res.returncode != 0:
        return []
    return [line.strip() for line in res.stdout.splitlines() if line.strip().startswith("localcode-")]


def list_localcode_docker_images() -> list[str]:
    """Return existing Docker image names starting with 'localcode-'."""
    try:
        res = subprocess.run(
            ["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if res.returncode != 0:
        return []
    images: list[str] = []
    for line in res.stdout.splitlines():
        raw = line.strip()
        if not raw.startswith("localcode-"):
            continue
        if raw.endswith(":<none>"):
            continue
        images.append(raw[:-7] if raw.endswith(":latest") else raw)
    return images


def cleanup_docker_artifacts(
    *,
    container_names: Iterable[str] = (),
    image_names: Iterable[str] = (),
    container_prefixes: tuple[str, ...] = (),
    image_prefixes: tuple[str, ...] = (),
) -> tuple[list[str], list[str]]:
    """Remove test/benchmark-created localcode-* containers (including ancestor containers) and images."""
    target_images = {img.strip() for img in image_names if img and img.strip().startswith("localcode-")}
    if image_prefixes:
        for existing_img in list_localcode_docker_images():
            if any(existing_img.startswith(p) for p in image_prefixes):
                target_images.add(existing_img)

    target_containers = {
        c.strip() for c in container_names if c and c.strip().startswith("localcode-")
    }
    if container_prefixes:
        for existing_c in list_localcode_docker_containers():
            if any(existing_c.startswith(p) for p in container_prefixes):
                target_containers.add(existing_c)

    for img in sorted(target_images):
        try:
            anc = subprocess.run(
                ["docker", "ps", "-a", "--filter", f"ancestor={img}", "--format", "{{.Names}}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
            if anc.returncode == 0:
                for line in anc.stdout.splitlines():
                    name = line.strip()
                    if name.startswith("localcode-"):
                        target_containers.add(name)
        except (OSError, subprocess.TimeoutExpired):
            pass

    removed_containers: list[str] = []
    for cname in sorted(target_containers):
        try:
            res = subprocess.run(
                ["docker", "rm", "-f", cname],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if res.returncode == 0:
                removed_containers.append(cname)
        except (OSError, subprocess.TimeoutExpired):
            pass

    removed_images: list[str] = []
    for img in sorted(target_images):
        try:
            res = subprocess.run(
                ["docker", "rmi", "-f", img],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if res.returncode == 0:
                removed_images.append(img)
        except (OSError, subprocess.TimeoutExpired):
            pass

    return removed_containers, removed_images
