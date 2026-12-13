"""Decide whether this process is running inside an interactive editor session.

Live run and resume are refused inside an interactive editor session, so that
study inputs are never sent to a model provider from a session whose transcript
and file access are outside the researcher's control.

This is an execution-environment gate, not a scientific control. A standalone
local shell must not be treated as an editor session merely because the
configuration lists a live provider.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

__all__ = [
    "EDITOR_LIVE_RUN_REFUSAL",
    "EDITOR_PROCESS_NAMES",
    "editor_environment_variables",
    "in_editor_session",
    "inspect_execution_environment",
]

EDITOR_LIVE_RUN_REFUSAL = (
    "A live run or resume must be executed in a standalone local shell, not inside an editor session, "
    "on authorised files. This process will not send experiment inputs."
)
_EDITOR_TERM_PROGRAMS = frozenset({"vscode", "cursor"})
EDITOR_PROCESS_NAMES = ("cursor",)
"""Process names treated as an interactive editor host (data, not prose)."""

_MARKER_NAMES = (".live-run-disallowed",)


def editor_environment_variables(environ: dict[str, str] | None = None) -> dict[str, str]:
    source = os.environ if environ is None else environ
    found: dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        if (
            upper.startswith("CURSOR")
            or upper.startswith("VSCODE")
            or (
                upper == "TERM_PROGRAM"
                and str(value).casefold() in _EDITOR_TERM_PROGRAMS
            )
        ):
            found[key] = value
    return found


def in_editor_session(environ: dict[str, str] | None = None) -> bool:
    return bool(inspect_execution_environment(environ=environ)["in_editor_session"])


def inspect_execution_environment(
    *,
    environ: dict[str, str] | None = None,
    cwd: Path | None = None,
    ancestors: list[str] | None = None,
) -> dict[str, Any]:
    env_hits = editor_environment_variables(environ)
    ancestor_names = _ancestor_process_names() if ancestors is None else list(ancestors)
    editor_named_ancestor = any(_looks_like_editor_process(name) for name in ancestor_names)
    marker = _marker_file(cwd or Path.cwd())
    term_program = (environ or os.environ).get("TERM_PROGRAM")
    return {
        "in_editor_session": bool(env_hits) or editor_named_ancestor or marker is not None,
        "editor_env_vars_present": bool(env_hits),
        "editor_env_var_names": sorted(env_hits),
        "term_program": term_program,
        "editor_named_ancestor": editor_named_ancestor,
        "ancestor_process_names": ancestor_names,
        "cwd": str((cwd or Path.cwd()).resolve()),
        "marker_file_present": marker is not None,
        "marker_file": marker,
        "config_flag_in_editor": False,
        "import_time_editor_state": False,
        "hard_coded_execution_policy_if_live_models": False,
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "executable": sys.executable,
    }


def _looks_like_editor_process(name: str) -> bool:
    stem = Path(name).stem.casefold()
    return any(
        stem == name or stem.startswith(f"{name} helper")
        for name in EDITOR_PROCESS_NAMES
    )


def _marker_file(cwd: Path) -> str | None:
    for name in _MARKER_NAMES:
        path = cwd / name
        if path.is_file():
            return str(path.resolve())
    return None


def _ancestor_process_names(limit: int = 16) -> list[str]:
    if sys.platform == "win32":
        return _windows_ancestors(limit)
    return _posix_ancestors(limit)


def _posix_ancestors(limit: int) -> list[str]:
    names: list[str] = []
    pid = os.getppid()
    for _ in range(limit):
        if pid <= 1:
            break
        comm = Path(f"/proc/{pid}/comm")
        status = Path(f"/proc/{pid}/status")
        if not comm.is_file() or not status.is_file():
            break
        names.append(comm.read_text(encoding="utf-8", errors="replace").strip())
        ppid = None
        for line in status.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("PPid:"):
                ppid = int(line.split()[1])
                break
        if ppid is None or ppid == pid:
            break
        pid = ppid
    return names


def _windows_ancestors(limit: int) -> list[str]:
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return []

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        return []
    entries: dict[int, tuple[str, int]] = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return []
        while True:
            entries[int(entry.th32ProcessID)] = (
                str(entry.szExeFile),
                int(entry.th32ParentProcessID),
            )
            if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        kernel32.CloseHandle(snapshot)

    names: list[str] = []
    pid = os.getppid()
    seen: set[int] = set()
    for _ in range(limit):
        if pid in seen or pid not in entries:
            break
        seen.add(pid)
        name, parent = entries[pid]
        names.append(name)
        if parent == pid:
            break
        pid = parent
    return names
