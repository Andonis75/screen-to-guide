"""Best-effort process-local Windows memory handling for CPU inference."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack, suppress
import ctypes
import os
import threading


class _ProcessCounters(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
        (field, ctypes.c_size_t) for field in (
            "peak_working_set", "working_set", "peak_paged", "paged", "peak_nonpaged",
            "nonpaged", "pagefile_usage", "peak_pagefile_usage")]


def _trim_if_needed(kernel):
    """Tell Windows it may reclaim this worker's resident pages. No permanent limit."""
    with suppress(AttributeError, OSError):
        status = windows_memory()
        if not status or status["available_physical_mib"] >= 1600:
            return False
        handle = ctypes.c_void_p(-1)
        counters = _ProcessCounters()
        counters.size = ctypes.sizeof(counters)
        if (kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.size)
                and counters.working_set > (8000 << 20)):
            # The two SIZE_T(-1) arguments request a one-time working-set trim.
            return bool(kernel.SetProcessWorkingSetSize(handle, ctypes.c_size_t(-1), ctypes.c_size_t(-1)))
    return False


def _watch_pressure(stop, kernel, stats):
    # A scan of the 27B weights can leave both mapped files and packed tensors
    # resident. Throttle requests so decoding does not repeatedly fault them in.
    delay = 1
    while not stop.wait(delay):
        if _trim_if_needed(kernel):
            stats["working_set_trims"] += 1
            delay = 35
        else:
            delay = 1


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
        (field, ctypes.c_uint64) for field in (
            "total_phys", "avail_phys", "total_page_file", "avail_page_file",
            "total_virtual", "avail_virtual", "avail_extended_virtual")]


def windows_memory():
    """Report commit headroom separately from physical RAM. Never change OS settings."""
    if os.name != "nt":
        return None
    status = _MemoryStatus()
    status.length = ctypes.sizeof(status)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
    except (AttributeError, OSError):
        return None
    return {"available_physical_mib": status.avail_phys >> 20,
            "available_commit_mib": status.avail_page_file >> 20}


def _windows_kernel():
    if os.name == "nt":
        return ctypes.windll.kernel32


@contextmanager
def inference_priority(low_memory, *, watch_pages=False):
    """Let Windows reclaim mapped pages from our CPU worker before foreground apps."""
    kernel = _windows_kernel() if low_memory else None
    if kernel is None:
        yield {}
        return
    handle = ctypes.c_void_p(-1)  # Windows pseudo-handle for this process only.
    previous = ctypes.c_uint32()
    medium = ctypes.c_uint32(3)
    size = ctypes.sizeof(previous)
    with ExitStack() as restore:
        with suppress(AttributeError, OSError):
            if (kernel.GetProcessInformation(handle, 0, ctypes.byref(previous), size)
                    and previous.value > medium.value
                    and kernel.SetProcessInformation(handle, 0, ctypes.byref(medium), size)):
                restore.callback(kernel.SetProcessInformation, handle, 0, ctypes.byref(previous), size)
        with suppress(AttributeError, OSError):
            normal, below_normal = 0x20, 0x4000
            if kernel.GetPriorityClass(handle) == normal and kernel.SetPriorityClass(handle, below_normal):
                restore.callback(kernel.SetPriorityClass, handle, normal)
        stats = {}
        if watch_pages:
            stats["working_set_trims"] = 0
            stop = threading.Event()
            monitor = threading.Thread(target=_watch_pressure, args=(stop, kernel, stats),
                                       name="screen-guide-memory", daemon=True)
            monitor.start()
            restore.callback(monitor.join)
            restore.callback(stop.set)
        yield stats
