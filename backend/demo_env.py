"""Safe isolated demo-environment manager for LedgerLens.

Commands (run from project root):
    .venv-backend/Scripts/python.exe backend/demo_env.py init
    .venv-backend/Scripts/python.exe backend/demo_env.py reset --confirm-demo-reset
    .venv-backend/Scripts/python.exe backend/demo_env.py start [--port 8000]

All operations are restricted to an explicitly marked demo directory (default:
`<project-root>/demo_data`). Default production data (`data/`), `samples/`,
source directories, parent-traversal paths, symlinks/junctions, and unmarked
non-empty directories are always rejected.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = Path(__file__).resolve().parent
RUN_LOCAL_SCRIPT = BACKEND_DIR / "run_local.py"
DEFAULT_PRODUCTION_DIR = PROJECT_ROOT / "data"
DEFAULT_DEMO_DIR = PROJECT_ROOT / "demo_data"
DEFAULT_FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
DEFAULT_PORT = 8000
MARKER_FILENAME = ".ledgerlens-demo-marker.json"
MARKER_APP = "LedgerLens"
MARKER_PURPOSE = "isolated_demo_data"
MARKER_SCHEMA_VERSION = 1

_PROTECTED_REPO_DIRS = (
    "samples",
    "backend",
    "frontend",
    "docs",
    "tools",
    "tests",
    "scripts",
    ".git",
)
_WINDOWS_REPARSE_POINT = 0x400


class DemoEnvError(RuntimeError):
    """Raised when a demo-environment safety check or preflight check fails."""


def _is_reparse_or_symlink(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & _WINDOWS_REPARSE_POINT)


def _paths_overlap(a: Path, b: Path) -> bool:
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


def _parse_port(raw: str | int) -> int:
    try:
        port = int(str(raw).strip())
    except ValueError as exc:
        raise DemoEnvError(f"Invalid port value: {raw!r}. Expected an integer in 1-65535.") from exc
    if not (1 <= port <= 65535):
        raise DemoEnvError(f"Port {port} is out of range. Expected 1-65535.")
    return port


def _marker_path(demo_dir: Path) -> Path:
    return demo_dir / MARKER_FILENAME


def _write_marker(demo_dir: Path) -> None:
    payload = {
        "app": MARKER_APP,
        "purpose": MARKER_PURPOSE,
        "schema_version": MARKER_SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _marker_path(demo_dir).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _has_valid_marker(demo_dir: Path) -> bool:
    marker = _marker_path(demo_dir)
    if not marker.is_file() or _is_reparse_or_symlink(marker):
        return False
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        isinstance(data, dict)
        and data.get("app") == MARKER_APP
        and data.get("purpose") == MARKER_PURPOSE
        and data.get("schema_version") == MARKER_SCHEMA_VERSION
    )


def validate_demo_dir(
    raw_dir: str | Path | None = None,
    *,
    project_root: Path = PROJECT_ROOT,
    production_dir: Path | None = None,
) -> Path:
    """Validate and return the resolved demo directory path, failing closed on risk."""
    if raw_dir is None or str(raw_dir).strip() == "":
        candidate = project_root / "demo_data"
    else:
        raw_text = str(raw_dir).strip()
        candidate = Path(raw_text)
        if ".." in candidate.parts:
            raise DemoEnvError(
                f"Refusing demo directory containing parent traversal ('..'): {raw_text}"
            )
        if not candidate.is_absolute():
            candidate = project_root / candidate

    if candidate.exists() and _is_reparse_or_symlink(candidate):
        raise DemoEnvError(f"Refusing symlink or junction demo directory: {candidate}")

    # Check if any intermediate existing path segment is a symlink/junction.
    parent = candidate
    while parent != parent.parent:
        if parent.exists() and _is_reparse_or_symlink(parent):
            raise DemoEnvError(f"Refusing demo directory under symlink or junction: {parent}")
        parent = parent.parent

    resolved = candidate.resolve()
    root_resolved = project_root.resolve()
    prod_resolved = (production_dir or (project_root / "data")).resolve()

    if resolved == resolved.parent:
        raise DemoEnvError(f"Refusing filesystem root as demo directory: {resolved}")
    if resolved == root_resolved:
        raise DemoEnvError(f"Refusing project root as demo directory: {resolved}")
    if root_resolved.is_relative_to(resolved):
        raise DemoEnvError(f"Refusing parent of project root as demo directory: {resolved}")
    if _paths_overlap(resolved, prod_resolved):
        raise DemoEnvError(
            f"Refusing production data directory (or nested path) for demo use: {resolved}"
        )

    for rel in _PROTECTED_REPO_DIRS:
        protected = (root_resolved / rel).resolve()
        if _paths_overlap(resolved, protected):
            raise DemoEnvError(
                f"Refusing protected repository path as demo directory: {resolved}"
            )

    if resolved.exists() and not resolved.is_dir():
        raise DemoEnvError(f"Demo directory path exists and is not a directory: {resolved}")

    return resolved


def _ensure_safe_tree_no_links(demo_dir: Path) -> None:
    """Fail closed if any nested entry inside demo_dir is a symlink or junction."""
    for current, dirnames, filenames in os.walk(demo_dir, followlinks=False):
        current_path = Path(current)
        for name in dirnames + filenames:
            entry = current_path / name
            if _is_reparse_or_symlink(entry):
                raise DemoEnvError(
                    f"Refusing to reset demo directory containing symlink or junction: {entry}"
                )


def init_demo_dir(
    raw_dir: str | Path | None = None,
    *,
    project_root: Path = PROJECT_ROOT,
    production_dir: Path | None = None,
) -> Path:
    """Initialize an isolated demo directory with its ownership marker file."""
    demo_dir = validate_demo_dir(
        raw_dir, project_root=project_root, production_dir=production_dir
    )
    if demo_dir.exists():
        entries = list(demo_dir.iterdir())
        if entries and not _has_valid_marker(demo_dir):
            raise DemoEnvError(
                f"Refusing to adopt non-empty directory without valid {MARKER_FILENAME}: {demo_dir}"
            )
    else:
        demo_dir.mkdir(parents=True, exist_ok=False)

    (demo_dir / "uploads").mkdir(exist_ok=True)
    (demo_dir / "pages").mkdir(exist_ok=True)
    if not _has_valid_marker(demo_dir):
        _write_marker(demo_dir)
    return demo_dir


def reset_demo_dir(
    raw_dir: str | Path | None = None,
    *,
    confirm: bool = False,
    project_root: Path = PROJECT_ROOT,
    production_dir: Path | None = None,
) -> dict[str, object]:
    """Safely wipe and recreate only the validated, marker-owned demo directory."""
    if not confirm:
        raise DemoEnvError(
            "Demo reset aborted: explicit confirmation flag --confirm-demo-reset is required."
        )

    demo_dir = validate_demo_dir(
        raw_dir, project_root=project_root, production_dir=production_dir
    )
    if not demo_dir.exists():
        init_demo_dir(demo_dir, project_root=project_root, production_dir=production_dir)
        return {
            "demo_dir": str(demo_dir),
            "existed": False,
            "removed_entries": [],
        }

    if not _has_valid_marker(demo_dir):
        raise DemoEnvError(
            f"Refusing to reset directory without valid {MARKER_FILENAME}: {demo_dir}"
        )

    _ensure_safe_tree_no_links(demo_dir)

    removed: list[str] = []
    for entry in sorted(demo_dir.iterdir(), key=lambda p: p.name):
        removed.append(entry.name)
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()

    (demo_dir / "uploads").mkdir(exist_ok=True)
    (demo_dir / "pages").mkdir(exist_ok=True)
    _write_marker(demo_dir)
    return {
        "demo_dir": str(demo_dir),
        "existed": True,
        "removed_entries": removed,
    }


def _print_startup_banner(demo_dir: Path, port: int) -> None:
    url = f"http://127.0.0.1:{port}"
    print("=" * 68)
    print("LedgerLens — Exhibition DEMO Mode (Loopback Only)")
    print("=" * 68)
    print(f"URL:              {url}")
    print("Bind address:     127.0.0.1 (local computer only; no LAN exposure)")
    print(f"Demo data dir:    {demo_dir}")
    print("Production data:  UNTOUCHED (default data/ directory is not used)")
    print("Sample sets:      samples/demo_clean/txn_0001_*.pdf (Matched)")
    print("                  samples/demo_clean/txn_0007_*.pdf (Discrepancy)")
    print("Runbook:          docs/DEMO_RUNBOOK.md")
    print("Shutdown:         Press Ctrl+C in this terminal to stop safely.")
    print("=" * 68, flush=True)


def start_demo(
    raw_dir: str | Path | None = None,
    *,
    port: str | int = DEFAULT_PORT,
    project_root: Path = PROJECT_ROOT,
    production_dir: Path | None = None,
    frontend_dist: Path | None = None,
    runner=subprocess.run,
) -> int:
    """Preflight checks + start canonical loopback launcher with scoped demo env."""
    parsed_port = _parse_port(port)
    demo_dir = init_demo_dir(
        raw_dir, project_root=project_root, production_dir=production_dir
    )

    dist_dir = frontend_dist or (project_root / "frontend" / "dist")
    if not (dist_dir.is_dir() and (dist_dir / "index.html").is_file()):
        raise DemoEnvError(
            "Production frontend build is missing (frontend/dist/index.html not found).\n"
            "Build it first from the project root:\n"
            "  cd frontend; npm ci; npm run build; cd .."
        )

    if not RUN_LOCAL_SCRIPT.is_file():
        raise DemoEnvError(f"Canonical launcher not found: {RUN_LOCAL_SCRIPT}")

    env = os.environ.copy()
    env["LEDGERLENS_DATA_DIR"] = str(demo_dir)
    env["LEDGERLENS_PORT"] = str(parsed_port)

    _print_startup_banner(demo_dir, parsed_port)
    cmd = [sys.executable, str(RUN_LOCAL_SCRIPT), "--port", str(parsed_port)]
    try:
        result = runner(cmd, cwd=str(project_root), env=env)
        return int(getattr(result, "returncode", 0))
    except KeyboardInterrupt:
        print("\nDemo server stopped.", flush=True)
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manage LedgerLens isolated demo data directory and local demo server."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Initialize the isolated demo data directory.")
    p_init.add_argument(
        "--data-dir",
        default=str(DEFAULT_DEMO_DIR),
        help="Demo directory path (default: <project-root>/demo_data).",
    )

    p_reset = sub.add_parser("reset", help="Safely wipe and recreate the isolated demo directory.")
    p_reset.add_argument(
        "--data-dir",
        default=str(DEFAULT_DEMO_DIR),
        help="Demo directory path (default: <project-root>/demo_data).",
    )
    p_reset.add_argument(
        "--confirm-demo-reset",
        action="store_true",
        help="Required explicit confirmation to clear the demo directory.",
    )

    p_start = sub.add_parser("start", help="Start LedgerLens in isolated loopback demo mode.")
    p_start.add_argument(
        "--data-dir",
        default=str(DEFAULT_DEMO_DIR),
        help="Demo directory path (default: <project-root>/demo_data).",
    )
    p_start.add_argument(
        "--port",
        default=DEFAULT_PORT,
        help="Loopback TCP port (1-65535, default: 8000).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            demo_dir = init_demo_dir(args.data_dir)
            print(f"Initialized isolated demo directory: {demo_dir}")
            print(f"Ownership marker: {_marker_path(demo_dir)}")
            return 0
        if args.command == "reset":
            summary = reset_demo_dir(args.data_dir, confirm=args.confirm_demo_reset)
            print(f"Target demo directory: {summary['demo_dir']}")
            removed = summary["removed_entries"]
            if summary["existed"]:
                print(f"Reset {len(removed)} top-level item(s): {', '.join(removed) or '(none)'}")
            else:
                print("Demo directory did not exist; created a clean isolated demo directory.")
            print("Fresh marker file written. Production data/ and samples/ were not touched.")
            return 0
        if args.command == "start":
            return start_demo(args.data_dir, port=args.port)
    except DemoEnvError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2 if "confirm-demo-reset" in str(exc) else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
