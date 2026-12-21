"""Simple polling watcher for .agent/modules/ with a 3-second stability debounce."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from pathlib import Path

from localcode.config import LocalCodeConfig
from localcode.git_ops import GitError
from localcode.graph.workflow import run_module
from localcode.llm.client import OllamaError
from localcode.runner import check_dependencies_passing, prepare_run_branch
from localcode.workspace import (
    ModuleSpecError,
    _module_sort_key,
    discover_module_specs,
    parse_module_spec,
    resolve_in_jail,
    update_module_status,
)

FileFingerprint = tuple[int, int, str]


class ModuleWatcher:
    """Poll .agent/modules/*.md and yield files only after remaining unchanged for debounce_seconds."""

    def __init__(
        self,
        project_root: Path,
        *,
        debounce_seconds: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
        seed_existing: bool = True,
    ) -> None:
        self.project_root = project_root.resolve()
        self.modules_dir = resolve_in_jail(self.project_root, ".agent/modules")
        self.debounce_seconds = debounce_seconds
        self.clock = clock
        self._known: dict[Path, FileFingerprint] = {}
        self._pending: dict[Path, tuple[FileFingerprint, float]] = {}

        if seed_existing:
            self._known = self._scan_fingerprints()

    def _fingerprint(self, path: Path) -> FileFingerprint | None:
        try:
            stat = path.stat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            return (stat.st_mtime_ns, stat.st_size, digest)
        except OSError:
            return None

    def _scan_fingerprints(self) -> dict[Path, FileFingerprint]:
        if not self.modules_dir.is_dir():
            return {}
        found: dict[Path, FileFingerprint] = {}
        for path in sorted(self.modules_dir.glob("*.md"), key=_module_sort_key):
            fp = self._fingerprint(path)
            if fp is not None:
                found[path] = fp
        return found

    def poll_once(self) -> list[Path]:
        """Scan modules folder once and return paths unchanged for >= debounce_seconds."""
        now = self.clock()
        current = self._scan_fingerprints()

        for gone in [p for p in list(self._pending) if p not in current]:
            self._pending.pop(gone, None)
        for gone in [p for p in list(self._known) if p not in current]:
            self._known.pop(gone, None)

        ready: list[Path] = []
        for path, fp in current.items():
            prev = self._known.get(path)
            if prev is None or prev != fp:
                # New or modified file: start / reset the quiet debounce window
                self._known[path] = fp
                self._pending[path] = (fp, now)
            elif path in self._pending:
                _, stable_since = self._pending[path]
                if (now - stable_since) >= self.debounce_seconds:
                    self._pending.pop(path, None)
                    ready.append(path)

        return sorted(ready, key=_module_sort_key)


def watch_modules(
    project_root: Path,
    *,
    client: object,
    app_config: LocalCodeConfig,
    run_name: str | None = None,
    poll_interval: float = 0.5,
    debounce_seconds: float = 3.0,
    confirm_callback: Callable[[str], bool] | None = None,
    confirm_dirty: Callable[[str], bool] | None = None,
    event_callback: Callable[[str], None] | None = None,
    max_cycles: int | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> list[str]:
    """Watch .agent/modules/ and run new or changed modules after debounce_seconds unchanged."""
    root = project_root.resolve()
    watcher = ModuleWatcher(
        root,
        debounce_seconds=debounce_seconds,
        clock=clock_fn,
        seed_existing=True,
    )
    executed: list[str] = []
    if event_callback:
        event_callback(
            f"Watching {watcher.modules_dir} (poll={poll_interval}s, debounce={debounce_seconds}s)..."
        )

    cycles = 0
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        ready_paths = watcher.poll_once()
        for spec_path in ready_paths:
            try:
                spec = parse_module_spec(spec_path)
            except ModuleSpecError as exc:
                if event_callback:
                    event_callback(f"[Spec error] {spec_path.name}: {exc}")
                continue

            discovered_ids = {s.module_id for _, s in discover_module_specs(root)}
            deps_ok, _, block_reason = check_dependencies_passing(root, spec, discovered_ids)
            if not deps_ok:
                update_module_status(
                    root,
                    spec.module_id,
                    "blocked",
                    last_error=block_reason,
                    retry_count=0,
                    files=[pf.path for pf in spec.production_files],
                )
                if event_callback:
                    event_callback(f"{spec.module_id}: {block_reason}")
                continue

            try:
                branch_name, effective_run = prepare_run_branch(
                    root, run_name, confirm_dirty=confirm_dirty
                )
                update_module_status(
                    root,
                    spec.module_id,
                    "running",
                    last_error="",
                    retry_count=0,
                    branch=branch_name or None,
                    files=[pf.path for pf in spec.production_files],
                )
                if event_callback:
                    event_callback(f"Detected change in {spec_path.name}; running {spec.module_id}...")
                final_state = run_module(
                    root,
                    spec,
                    client=client,
                    app_config=app_config,
                    run_name=effective_run,
                    confirm_callback=confirm_callback,
                    confirm_dirty=confirm_dirty,
                    ensure_branch=False,
                    branch_name=branch_name,
                )
                executed.append(spec.module_id)
                if event_callback:
                    event_callback(
                        f"{spec.module_id}: {str(final_state['status']).upper()} "
                        f"(retries: {final_state['retry_count']})"
                    )
            except (GitError, OllamaError, ModuleSpecError) as exc:
                if event_callback:
                    event_callback(f"{spec.module_id} error: {exc}")

        if max_cycles is None or cycles < max_cycles:
            sleep_fn(poll_interval)

    return executed
