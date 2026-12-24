"""Track active child subprocesses under a job's cancel event so shutdown can end them cleanly."""

from __future__ import annotations

import contextlib
import subprocess
import threading
from collections.abc import Callable, Iterator

_LOCK = threading.Lock()
_ACTIVE: dict[threading.Event, list[tuple[subprocess.Popen, Callable[[], None] | None]]] = {}


@contextlib.contextmanager
def track_process(
    cancel: threading.Event | None,
    process: subprocess.Popen,
    on_cancel: Callable[[], None] | None = None,
) -> Iterator[subprocess.Popen]:
    """Register a running child process (and optional cleanup callback) under `cancel` until it finishes."""
    if cancel is None:
        yield process
        return

    entry = (process, on_cancel)
    with _LOCK:
        _ACTIVE.setdefault(cancel, []).append(entry)

    try:
        yield process
    finally:
        with _LOCK:
            entries = _ACTIVE.get(cancel)
            if entries is not None:
                try:
                    entries.remove(entry)
                except ValueError:
                    pass
                if not entries:
                    _ACTIVE.pop(cancel, None)


def terminate_tracked(cancel: threading.Event, timeout: float = 2.0) -> bool:
    """Terminate any child processes still registered under `cancel` and run their cleanup callbacks.

    Returns True if any tracked entry was found.
    """
    with _LOCK:
        entries = list(_ACTIVE.get(cancel, ()))

    if not entries:
        return False

    for process, on_cancel in reversed(entries):
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

        if on_cancel is not None:
            try:
                on_cancel()
            except Exception:
                pass

        if process.poll() is None:
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                    process.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass

    return True
