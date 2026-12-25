"""Admission checks for memory-heavy local image jobs."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass

GIB = 1024 ** 3


@dataclass(frozen=True)
class MemoryStatus:
    available_commit: int
    commit_limit: int
    memory_load_percent: int


def memory_status() -> MemoryStatus | None:
    """Return Windows commit headroom, or None if telemetry is unavailable."""
    if os.name != "nt":
        return None

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MEMORYSTATUSEX()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return MemoryStatus(int(status.ullAvailPageFile), int(status.ullTotalPageFile), int(status.dwMemoryLoad))


def minimum_available_commit() -> int:
    try:
        gib = max(4.0, min(48.0, float(os.environ.get("PET_STUDIO_MIN_AVAILABLE_COMMIT_GB", "12"))))
    except (TypeError, ValueError):
        gib = 12.0
    return int(gib * GIB)


def admission_error(status: MemoryStatus | None, minimum: int | None = None) -> str | None:
    """Explain why a heavy task should wait. Unknown telemetry stays permissive."""
    if status is None:
        return None
    minimum = minimum_available_commit() if minimum is None else int(minimum)
    if status.available_commit < minimum:
        available, required = status.available_commit / GIB, minimum / GIB
        return (f"系统可提交内存余量约 {available:.1f} GB，低于安全启动线 {required:.1f} GB。"
                "请等待后台任务结束或释放内存后重试。")
    return None
