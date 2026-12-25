"""What the wizard knows about the setup.

The player's choice on the start page becomes a plan (plan.py): jobs run one after the other, each one job of
engine/jobs.py.

  environment   prepare                doctor, runner, prefix                   left out when it is already ready
  aio-launcher  install aio-launcher   aio-launcher, arena, shortcuts
  aotr          install aotr           aotr-download, aotr-unpack, aotr-install, aotr-settings. The job
                                       downloads the file from ModDB itself

States:
  checking   asking the setup what is already installed (or re-checking the system)
  idle       nothing running; the setup is not complete: the start page
  running    a job of the plan is running
  removing   a program is being taken out of the game environment
  repairing  the game environment is being repaired without deleting games
  cancelled  the plan stopped cleanly between steps
  failed     a step failed; retrying may help
  blocked    the system itself needs a change (a failed system check); the user must act, then recheck
  unavailable  the configured custom storage folder is missing (external drive disconnected)
  done       the setup is complete: the home screen
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ..engine import events
from ..engine import programs as engine_programs
from ..engine.games import GAMES
from ..engine.jobs import PrepareJob
from .plan import Plan

# The sandbox cannot see the firewall. Settings has a section for it.
HIDDEN_CHECKS = {"firewall"}
MAX_LOG_LINES = 2000


@dataclass(frozen=True)
class Problem:
    """A failed system check and its fix command, if there is one."""

    message: str
    command: str | None


class SetupModel:
    def __init__(self) -> None:
        self.state = "checking"
        self.log: list[str] = []
        self.log_version = 0
        self.status: events.SetupStatus | None = None  # known after a status check
        self.plan = Plan()
        self.job: str | None = None  # the job that is running, or failed
        self.removing: str | None = None  # the program being removed, while the state is "removing"
        self.aotr_zip: Path | None = None  # local Age of the Ring zip chosen by the player, or None for ModDB
        self._reset_run()

    def resumes(self, programs: Iterable[str]) -> bool:
        """True when the same choice continues a stopped plan."""
        return self.paused and self.plan.same_choice(programs)

    def begin_plan(self, programs: Iterable[str] | None = None) -> bool:
        """Plan the choice (the last one if `programs` is None). False when nothing is chosen."""
        if not self.plan.begin(programs, self.environment_ready, from_home=self.state == "done"):
            return False

        self.job = None
        self._reset_run(keep_checks=True)
        return True

    def begin_job(self, name: str) -> None:
        """A job of the plan starts."""
        self.job = name
        self.plan.begin_job(name)
        # Only the environment job runs system checks. Settings keeps showing the last ones.
        self._reset_run(keep_checks=name != PrepareJob.KEY)
        self.state = "running"

    def _reset_run(self, keep_checks: bool = False) -> None:
        """Forget what the last script run reported. Step results stay."""
        self.current: str | None = None
        self.progress: int | None = None
        self.done_bytes: int | None = None
        self.total_bytes: int | None = None
        self.speed: int | None = None  # bytes per second of the download that is running
        if not keep_checks:
            self.checks: dict[str, events.Check] = {}
            self.fixes: dict[str, str] = {}
        self.error: events.Error | None = None
        self.cancel_requested = False
        self._saw_done = False
        self._saw_cancelled = False

    def begin_check(self) -> None:
        """Start a status or recheck question. Drops old check results."""
        self.state = "checking"
        self.removing = None
        self.checks.clear()
        self.fixes.clear()
        self.error = None

    def begin_remove(self, program: str) -> None:
        """A program is being removed. The plan that finished before stays as it was."""
        self.state = "removing"
        self.removing = program
        self.error = None

    def begin_repair(self) -> None:
        """The game environment is being repaired. Drops old check results."""
        self.state = "repairing"
        self.removing = None
        self.checks.clear()
        self.fixes.clear()
        self.error = None

    def begin_quiet_check(self) -> None:
        """Run the system checks again and keep the current state."""
        self.checks.clear()
        self.fixes.clear()

    def request_cancel(self) -> None:
        """Request cancellation of the current job, if it is running."""
        if self.state == "running":
            self.cancel_requested = True

    def feed_event(self, event: events.Event) -> None:
        """What a job reported. Its log lines and warnings go into the log the player can copy."""
        if isinstance(event, events.Log):
            self._add_to_log(event.text)
        elif isinstance(event, events.Warn):
            self._add_to_log(f"WARNING: {event.message}")
        self._apply(event)

    def _add_to_log(self, text: str) -> None:
        """Add a line to the job log, keeping it within the maximum number of lines."""
        self.log.append(text)
        self.log_version += 1
        if len(self.log) > MAX_LOG_LINES:
            del self.log[: len(self.log) - MAX_LOG_LINES]

    def _apply(self, e: events.Event) -> None:
        """Apply an event to the model, updating its state accordingly."""
        steps = self.plan.steps

        if isinstance(e, events.Step):
            if e.id not in steps:
                return
            self.progress = None
            self.done_bytes = None
            self.total_bytes = None
            self.speed = None
            if e.status == "start":
                steps[e.id] = "running"
                self.current = e.id
            else:
                steps[e.id] = "done" if e.status == "done" else "skipped"
                if self.current == e.id:
                    self.current = None
        elif isinstance(e, events.Progress):
            self.progress = e.percent
            self.done_bytes = e.done_bytes
            self.total_bytes = e.total_bytes
        elif isinstance(e, events.Speed):
            self.speed = e.bytes_per_second
        elif isinstance(e, events.Check):
            self.checks[e.id] = e
        elif isinstance(e, events.Fix):
            self.fixes[e.check_id] = e.command
        elif isinstance(e, events.Error):
            self.error = e
            if e.step in steps:
                steps[e.step] = "failed"
        elif isinstance(e, events.Cancelled):
            self._saw_cancelled = True
        elif isinstance(e, events.Done):
            self._saw_done = True
        elif isinstance(e, events.SetupStatus):
            self.status = e

    def finish_status(self, exit_code: int) -> None:
        """Handle the completion of the status job."""
        if exit_code == 0 and not self.known.storage_available:
            self.state = "unavailable"
        elif exit_code == 0 and self.known.complete:
            self.state = "done"
        else:
            self.state = "idle"

    def finish_check(self, exit_code: int) -> None:
        """Handle the completion of a recheck job. Back to `blocked` if it still fails."""
        if exit_code != 0:
            self.error = events.Error("doctor", "Your system still needs a change.")
            self.state = "blocked"

    def finish_install(self, exit_code: int) -> str | None:
        """A job ended. Returns the next job, or None when the plan is over or stopped (see `state`)."""
        if self.state != "running":
            return None
        if self._saw_cancelled:
            # An install started from the home screen returns there. A setup pauses.
            self.state = "done" if self.plan.started_from_home else "cancelled"
            self.current = None
            return None
        if self._saw_done and exit_code == 0:
            self.current = None
            if self.job == "aotr":
                self.aotr_zip = None
            self.plan.finish_job(self.job)  # DONE means the job finished
            following = self.plan.first_unfinished_job()
            if following is None:
                self.aotr_zip = None
                self.state = "done"
                self.plan.just_finished = True
            elif self.cancel_requested:
                # A job cannot stop inside its last step. Stop before the next job.
                self.state = "done" if self.plan.started_from_home else "cancelled"
                return None
            return following
        if self.error is None:
            self.error = events.Error(self.current, f"The setup stopped unexpectedly (exit {exit_code}).")
        self.state = "blocked" if self.error.step == "doctor" else "failed"
        return None

    @property
    def paused(self) -> bool:
        """A stopped setup. The start page offers to resume it."""
        return self.state == "cancelled"

    @property
    def known(self) -> events.SetupStatus:
        """The last status reported, or an empty one before the first status check."""
        if self.status is None:
            return events.SetupStatus()

        return self.status

    @property
    def environment_ready(self) -> bool:
        return self.known.prefix_ready

    @property
    def graphics(self) -> str:
        """The graphics backend: `vulkan` (DXVK) or `opengl` (WineD3D)."""
        return self.known.graphics

    @property
    def graphics_label(self) -> str:
        """Human-readable label for the graphics backend."""
        return "OpenGL (WineD3D)" if self.graphics == "opengl" else "Vulkan (DXVK)"

    @property
    def has_home_screen(self) -> bool:
        """Something is installed, so leaving the plan lands on the home screen. Known only after a status check."""
        return self.known.complete

    @property
    def step_number(self) -> int:
        """1-based position of the running step in the plan, or of the next one when none runs."""
        return self.plan.step_number(self.current)

    @property
    def last_check_message(self) -> str:
        """Message of the last system check, if any."""
        return next(reversed(self.checks.values())).message if self.checks else ""

    @property
    def problems(self) -> list[Problem]:
        """List of failed system checks as Problem instances."""
        return [Problem(c.message, self.fixes.get(cid)) for cid, c in self.checks.items() if c.level == "fail"]

    def is_installed(self, program: str) -> bool:
        """Known only after a status check."""
        return program in self.known.programs

    @property
    def games(self) -> list[str]:
        """Return a list of installed game names. Known only after a status check."""
        names = []

        for game in GAMES:
            if game.key in self.known.games:
                names.append(game.name)

        return names

    @property
    def check_rows(self) -> list[tuple[str, str, str, str | None]]:
        """Return a list of shown checks as (id, level, message, fix command) tuples, problems first."""
        rows = [
            (cid, c.level, c.message, self.fixes.get(cid)) for cid, c in self.checks.items() if cid not in HIDDEN_CHECKS
        ]
        order = {"fail": 0, "warn": 1, "ok": 2}
        return sorted(rows, key=lambda r: order[r[1]])

    @property
    def failed_step(self) -> str | None:
        """Return the step that failed, if any."""
        return self.error.step if self.error else None

    @property
    def games_line(self) -> str:
        """The home screen's top sentence. Empty when games are installed or there is no AIO Launcher."""
        has_installer = False

        for program in engine_programs.EVERY_PROGRAM:
            if program.installs_games and self.is_installed(program.key):
                has_installer = True

        if not has_installer:
            return ""

        for game in GAMES:
            if game.key in self.known.games and engine_programs.program(game.installed_by).installs_games:
                return ""

        if self.plan.just_finished:
            return "Setup is complete. Open the AIO Launcher to install your games."

        return "No games installed yet. Open the AIO Launcher to install them."

    def log_text(self, last: int = 400) -> str:
        """Return the last `last` lines of the job log for the Copy log feature."""
        return "\n".join(self.log[-last:])


def speed_text(bytes_per_second: int) -> str:
    """ "3.2 MB/s" or "640 KB/s"."""
    if bytes_per_second >= 1_000_000:
        return f"{bytes_per_second / 1_000_000:.1f} MB/s"

    return f"{bytes_per_second // 1000} KB/s"


def size_text(done_bytes: int, total_bytes: int | None = None) -> str:
    """Format transferred bytes, e.g. "7.2 / 19.0 GB", "145 / 300 MB", or "12.4 MB"."""
    done = max(0, done_bytes)

    if total_bytes is not None and total_bytes > 0:
        if total_bytes >= 1_000_000_000:
            return f"{done / 1_000_000_000:.1f} / {total_bytes / 1_000_000_000:.1f} GB"
        if total_bytes >= 100_000_000:
            return f"{done / 1_000_000:.0f} / {total_bytes / 1_000_000:.0f} MB"
        if total_bytes >= 1_000_000:
            return f"{done / 1_000_000:.1f} / {total_bytes / 1_000_000:.1f} MB"
        if total_bytes >= 1_000:
            return f"{done / 1_000:.0f} / {total_bytes / 1_000:.0f} KB"
        return f"{done} / {total_bytes} B"

    if done >= 1_000_000_000:
        return f"{done / 1_000_000_000:.1f} GB"
    if done >= 1_000_000:
        return f"{done / 1_000_000:.1f} MB"
    if done >= 1_000:
        return f"{done // 1_000} KB"
    return f"{done} B"


def eta_text(remaining_bytes: int, bytes_per_second: int | None) -> str:
    """Format estimated time remaining, e.g. "~35 s left", "~42 min left", or "~1 h 12 min left"."""
    if bytes_per_second is None or bytes_per_second <= 0 or remaining_bytes <= 0:
        return ""

    seconds = max(1, round(remaining_bytes / bytes_per_second))
    if seconds < 60:
        return f"~{seconds} s left"

    minutes = round(seconds / 60)
    if minutes < 60:
        return f"~{minutes} min left"

    hours, rem_minutes = divmod(minutes, 60)
    if rem_minutes == 0:
        return f"~{hours} h left"
    return f"~{hours} h {rem_minutes} min left"
