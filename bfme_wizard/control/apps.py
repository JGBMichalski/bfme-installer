"""Start programs and watch whether they still run. No GTK.

A program that ends within seconds without a reported setup error is the only sign that it failed to start, since Wine
reports no error (and may return a non-zero exit code even after a normal session). It is reported softly, since a player
may close it that fast on purpose.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib  # noqa: E402

from ..engine.events import Error, Event, Log, Progress, Speed, Warn
from ..engine.programs import EVERY_PROGRAM
from .model import speed_text

QUICK_EXIT_SECONDS = 15
QUICK_EXIT_NOTE = "Closed after a few seconds. If it didn't open, see Settings."
LAUNCH_ERROR_FALLBACK = "Could not start the program."
GAME_LAUNCH_ERROR_FALLBACK = "Could not start the game."

# engine.jobs.open_program: (program, emit, cancel) -> exit status. It returns when the program ends.
OpenProgram = Callable[..., int]


class AppLauncher:
    """state per app: idle | running | quick (ended within QUICK_EXIT_SECONDS) | error (failed before starting)"""

    def __init__(
        self,
        open_program: OpenProgram,
        on_change: Callable[[], None],
        quick_seconds: float = QUICK_EXIT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        on_event: Callable[[Event], None] | None = None,
        keys: Iterable[str] | None = None,
        fallback_error: str = LAUNCH_ERROR_FALLBACK,
    ) -> None:
        self.open_program = open_program
        self.on_change = on_change
        self.quick_seconds = quick_seconds
        self._clock = clock
        self._on_event = on_event
        self._fallback_error = fallback_error
        self.state: dict[str, str] = {}
        self.errors: dict[str, str | None] = {}
        self.updating: dict[str, bool] = {}
        self.speed: dict[str, int | None] = {}

        tracked = (program.key for program in EVERY_PROGRAM) if keys is None else keys
        for key in tracked:
            self.state[key] = "idle"
            self.errors[key] = None
            self.updating[key] = False
            self.speed[key] = None

    @property
    def any_running(self) -> bool:
        """Return True if any app is currently running, False otherwise."""
        return any(v == "running" for v in self.state.values())

    def running_label(self, name: str) -> str:
        """Status text shown while a program is updating or running."""
        if not self.updating.get(name):
            return "Running"

        speed = self.speed.get(name)
        if speed is not None:
            return f"Updating... · {speed_text(speed)}"

        return "Updating..."

    def start(self, name: str) -> None:
        """Start the app with the given name, if it is not already running."""

        def handle_event(event: Event) -> bool:
            """Apply a single event from OpenJob on the main loop."""
            if self._on_event is not None and isinstance(event, (Log, Warn)):
                self._on_event(event)

            if self.state.get(name) != "running":
                return False

            changed = False
            if isinstance(event, Speed):
                if not self.updating[name] or self.speed[name] != event.bytes_per_second:
                    self.updating[name] = True
                    self.speed[name] = event.bytes_per_second
                    changed = True
            elif isinstance(event, Progress):
                if not self.updating[name]:
                    self.updating[name] = True
                    changed = True
            elif isinstance(event, Log):
                if event.text.startswith(("A new ", "Downloading ")) and not self.updating[name]:
                    self.updating[name] = True
                    changed = True
                elif event.text.startswith("Starting ") and (self.updating[name] or self.speed[name] is not None):
                    self.updating[name] = False
                    self.speed[name] = None
                    changed = True

            if changed:
                self.on_change()

            return False  # an idle callback that returns True would run again

        def ended(error: str | None, elapsed: float) -> bool:
            """Handle the end of the app's execution."""
            self.updating[name] = False
            self.speed[name] = None

            if error is not None:
                self.state[name] = "error"
                self.errors[name] = error
            elif elapsed < self.quick_seconds:
                self.state[name] = "quick"
                self.errors[name] = None
            else:
                self.state[name] = "idle"
                self.errors[name] = None

            self.on_change()
            return False  # an idle callback that returns True would run again

        def work() -> None:
            """Run the app and report any launch error and how long it ran."""
            nonlocal started
            error: str | None = None

            def emit(event: Event) -> None:
                nonlocal started, error
                if isinstance(event, Error):
                    error = event.message
                elif isinstance(event, Log) and event.text.startswith("Starting "):
                    # Count quick exits from when the program actually launches, not including update downloads.
                    started = self._clock()
                GLib.idle_add(handle_event, event)

            try:
                self.open_program(name, emit, threading.Event())
            except Exception as exc:
                error = str(exc) or self._fallback_error
                GLib.idle_add(handle_event, Log(f"ERROR: {error}"))

            elapsed = self._clock() - started
            GLib.idle_add(ended, error, elapsed)

        if name not in self.state or self.state[name] == "running":
            return

        started = self._clock()
        self.state[name] = "running"
        self.errors[name] = None
        self.updating[name] = False
        self.speed[name] = None
        self.on_change()

        threading.Thread(target=work, daemon=True).start()
