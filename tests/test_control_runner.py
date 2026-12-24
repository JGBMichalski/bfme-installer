"""control.runner and engine.processes: waiting for cleanup and ending tracked subprocesses on terminate."""

import subprocess
import sys
import threading
import time

from bfme_wizard.control.runner import JobRunner
from bfme_wizard.engine.processes import track_process


def test_terminate_waits_for_worker_to_clean_up_child_process():
    runner = JobRunner()
    started = threading.Event()
    cleaned_up = threading.Event()
    child_holder: list[subprocess.Popen] = []

    def job(_emit, cancel):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        child_holder.append(proc)
        with track_process(cancel, proc):
            started.set()
            cancel.wait(30)
            proc.terminate()
            proc.wait(timeout=5)
            cleaned_up.set()
        return 130

    runner.run(job, lambda _e: None, lambda _c: None)
    assert started.wait(timeout=5)

    runner.terminate(timeout=5.0)

    assert cleaned_up.is_set()
    assert child_holder[0].poll() is not None


def test_terminate_kills_tracked_child_if_worker_does_not_exit_in_time():
    runner = JobRunner()
    started = threading.Event()
    on_cancel_called = threading.Event()
    child_holder: list[subprocess.Popen] = []

    def job(_emit, cancel):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        child_holder.append(proc)
        with track_process(cancel, proc, on_cancel=on_cancel_called.set):
            started.set()
            proc.wait()  # ignores cancel; relies on terminate_tracked
        return 130

    runner.run(job, lambda _e: None, lambda _c: None)
    assert started.wait(timeout=5)

    begin = time.monotonic()
    runner.terminate(timeout=0.1)

    assert time.monotonic() - begin < 3.0
    assert on_cancel_called.is_set()
    assert child_holder[0].poll() is not None


def test_terminate_respects_timeout_for_unresponsive_worker():
    runner = JobRunner()
    started = threading.Event()
    release = threading.Event()

    def job(_emit, _cancel):
        started.set()
        release.wait(10)
        return 0

    try:
        runner.run(job, lambda _e: None, lambda _c: None)
        assert started.wait(timeout=5)

        begin = time.monotonic()
        runner.terminate(timeout=0.1)
        elapsed = time.monotonic() - begin

        assert elapsed < 1.0
    finally:
        release.set()


def test_terminate_when_idle_is_a_noop():
    runner = JobRunner()
    runner.terminate()
