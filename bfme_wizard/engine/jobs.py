"""The jobs the wizard runs. Each wraps the setup's steps with what a whole job needs: the setup lock, the steps it reports,
where things stand when it ends, and its errors.

`Engine` is what the window calls. Every job takes (emit, cancel) and returns an exit status.
"""

from __future__ import annotations

import os
import threading
from abc import ABC, abstractmethod
from pathlib import Path

from .config import ConfigError, ConfigFile
from .context import Context
from .errors import JobCancelled, SetupError
from .events import Cancelled, Done, Emit, Error, Fix, Log, Progress, SetupStatus, Step, Warn
from .game_environment import GameEnvironment
from .games import GAMES, game
from .lock import SetupLock
from .menu_shortcuts import MenuShortcuts
from .paths import Paths
from .programs import EVERY_PROGRAM, program
from .proton import NO_WINE_SERVER, Proton
from .storage import free_gb, is_portal_path, same_folder, validate_storage
from .system_check import SystemCheck

OK = 0
FAILED = 1
STOPPED = 130
SET_UP_FIRST = "Set up the game environment first."


class Job(Context, ABC):
    """One run of a job: the context its actions work with, the step it is on (an error names it), and how it ends."""

    def __init__(
        self, emit: Emit, cancel: threading.Event | None = None, environ: dict[str, str] | None = None
    ) -> None:
        super().__init__(Paths.of(environ), emit=emit, cancel=cancel, environ=environ)
        self.environment = GameEnvironment(self.paths)
        self.step: str | None = None

    @abstractmethod
    def body(self) -> int | None:
        """What the job does. Raises SetupError when it fails, or returns an exit status (None means OK)."""

    def run(self) -> int:
        """Run the body and turn how it ended into events and an exit status."""
        try:
            self.config = ConfigFile(self.paths.config).load(self.environ)
        except ConfigError as error:
            self.emit(Error(None, str(error)))
            return FAILED

        try:
            code = self.body()
        except JobCancelled:
            self.emit(Cancelled())
            self.emit(Log("Stopped before the next step."))
            return STOPPED
        except SetupError as error:
            self.emit(Log(f"ERROR: {error}"))
            self.emit(Error(self.step, str(error)))
            return FAILED

        return OK if code is None else code

    # Steps

    def start(self, step: str) -> None:
        """Begin a step. A stop the player asked for takes effect here, between steps."""
        self.stop_if_asked()
        self.step = step
        self.emit(Step(step, "start"))

    def done(self, step: str) -> None:
        self.emit(Step(step, "done"))
        self.step = None

    def skip(self, step: str) -> None:
        self.stop_if_asked()
        self.emit(Step(step, "skip"))

    def lock(self):
        """Only one setup changes the game environment at a time."""
        return SetupLock(self.paths, self.environ)

    # Where things stand

    def setup_status(self) -> SetupStatus:
        """Where the setup stands."""
        available = self.paths.storage_available
        ready = available and self.environment.ready()
        programs = set()
        games = set()
        any_program = False

        if available:
            for each in EVERY_PROGRAM:
                if each.installed(self.paths):
                    programs.add(each.key)

                    if not each.is_tool:
                        any_program = True

            for game in GAMES:
                if game.installed(self.paths):
                    games.add(game.key)

        storage_free = None

        if available:
            if self.paths.has_custom_storage:
                storage_free = free_gb(self.paths.storage)
            else:
                storage_free = free_gb(self.paths.base, must_exist=False)

        return SetupStatus(
            prefix_ready=ready,
            programs=frozenset(programs),
            games=frozenset(games),
            complete=ready and any_program,
            graphics=self.config.graphics,
            gpu=self.config.gpu,
            fps_counter=GameEnvironment.fps_counter_on(self.config),
            graphics_cards=self.cards.count,
            storage_path=str(self.paths.storage) if self.paths.has_custom_storage else "",
            storage_available=available,
            storage_free_gb=storage_free,
        )

    def report_status(self) -> None:
        self.emit(self.setup_status())

    def finish(self, *lines: str) -> None:
        """End with where things stand, then any last words for the player."""
        self.report_status()
        self.emit(Done())

        for line in lines:
            self.emit(Log(line))

    # The game environment

    def ensure_storage(self, *, probe: bool = True) -> None:
        """Verify that a custom storage folder is connected and usable before touching it."""
        if not self.paths.has_custom_storage:
            return

        if not is_portal_path(self.paths.storage) and not self.paths.storage_available:
            raise SetupError(
                f"The folder '{self.paths.storage}' is not connected. "
                "If it is on an external drive, connect the drive and try again."
            )

        problem = validate_storage(
            self.paths.storage,
            environ=self.environ,
            probe=probe,
            disallow_inside=(self.paths.base,),
        )

        if problem is not None:
            if problem.fix:
                self.emit(Fix("storage", problem.fix))

            raise SetupError(problem.message)

    def _ensure_downloads_dir(self) -> None:
        """Create the downloads folder without recreating a disconnected custom storage root."""
        self.paths.downloads.mkdir(parents=not self.paths.has_custom_storage, exist_ok=True)

    def ensure_runner(self, *, probe: bool = True) -> Proton:
        """Proton, ready to run programs. It is the context's Proton from then on."""
        self.ensure_storage(probe=probe)

        for folder in (self.paths.base, self.paths.logs):
            folder.mkdir(parents=True, exist_ok=True)

        self._ensure_downloads_dir()

        # Without the 32-bit extensions Proton's container fails silently, so stop here with the fix.
        check = SystemCheck(self.paths, self.config, environ=self.environ, cards=self._cards)

        if check.flatpak_32bit_missing():
            for line in check.FLATPAK_32BIT_HELP.splitlines():
                self.emit(Log(line))

            raise SetupError("The 32-bit Flatpak extensions are not installed.")

        def progress(percent: int) -> None:
            self.emit(Progress(percent))

        self.proton = Proton(self.paths, self.config, cards=self._cards)
        self.proton.ensure(progress, self.cancel, self.emit)
        return self.proton

    def ensure_prefix(self, *, probe: bool = True) -> Proton:
        """Proton and a ready game environment with the current settings."""
        self.ensure_runner(probe=probe)
        self.environment.prepare(self)
        return self.proton

    def need_prefix(self) -> None:
        if not self.environment.ready():
            raise SetupError(SET_UP_FIRST)


class StatusJob(Job):
    def body(self) -> None:
        self.report_status()


class CheckJob(Job):
    """The system check alone."""

    def body(self) -> None:
        if not SystemCheck(self.paths, self.config, environ=self.environ, cards=self.cards).run(self.emit):
            raise SetupError("The system check found a problem.")


class SyncShortcutsJob(Job):
    def body(self) -> None:
        if not self.paths.storage_available:
            return

        if not MenuShortcuts(self.paths, self.environ).sync(self.emit):
            raise SetupError("The shortcuts could not be updated.")


class PrepareJob(Job):
    """The game environment: the system check, Proton, and the prefix."""

    # The plan's name for it, beside the programs' keys.
    KEY = "environment"
    # (step id, title, description) of each step, as the install page shows them
    STEPS = (
        ("doctor", "Check your system", "Making sure your computer has what the games need."),
        ("runner", "Get Proton", "Downloading the compatibility layer that runs Windows games."),
        ("prefix", "Create the game environment", "Setting up a private folder for the launchers and games."),
    )

    def body(self) -> None:
        self.start("doctor")

        if not SystemCheck(self.paths, self.config, environ=self.environ, cards=self.cards).run(self.emit):
            raise SetupError("Your system needs a change first. Fix the problems above, then try again.")

        self.done("doctor")

        with self.lock():
            self.start("runner")
            self.ensure_runner()
            self.done("runner")
            self.start("prefix")

            if not self.environment.ready():
                self.environment.detect_graphics(self)
                # A new choice of graphics changes how Proton runs the programs.
                self.renew_proton()

            self.environment.prepare(self)
            self.done("prefix")
            self.finish("The game environment is ready.")


class InstallJob(Job):
    """Install one program, by its own steps (Program.run_install). Needs the game environment."""

    # A program that shows its shortcuts as a step of its own lists this among its steps.
    SHORTCUTS_STEP = "shortcuts"

    def __init__(self, key: str, *args, aotr_zip: Path | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.key = key
        self.aotr_zip = aotr_zip

    def body(self) -> None:
        chosen = program(self.key)

        with self.lock():
            self.ensure_storage(probe=False)
            self.need_prefix()
            self.paths.logs.mkdir(parents=True, exist_ok=True)
            self._ensure_downloads_dir()

            lines = chosen.run_install(self)
            step_ids = []

            for step_id, _title, _description in chosen.steps:
                step_ids.append(step_id)

            # The program is installed whatever happens here, and sync says what went wrong.
            if self.SHORTCUTS_STEP in step_ids:
                self.start(self.SHORTCUTS_STEP)

            MenuShortcuts(self.paths, self.environ).sync(self.emit)

            if self.SHORTCUTS_STEP in step_ids:
                self.done(self.SHORTCUTS_STEP)

            self.finish(*lines)


class RemoveJob(Job):
    """Remove one program from the game environment, with its shortcut."""

    def __init__(self, key: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.key = key

    def body(self) -> None:
        with self.lock():
            self.ensure_storage(probe=False)
            program(self.key).remove(self)
            MenuShortcuts(self.paths, self.environ).sync(self.emit)
            self.finish()


class SwitchGraphicsJob(Job):
    def __init__(self, backend: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.backend = backend

    def body(self) -> None:
        with self.lock():
            self.environment.set_graphics(self, self.backend)
            self.report_status()
            self.emit(Done())


class ChangeOptionJob(Job):
    """Save the graphics card or the FPS counter."""

    def __init__(self, option: str, value: str | int, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.option = option
        self.value = value

    def body(self) -> None:
        with self.lock():
            self.environment.set_option(self, self.option, self.value)
            self.report_status()
            self.emit(Done())


class SetStorageJob(Job):
    """Save a custom folder for the game environment and downloads, or return to the default."""

    def __init__(self, path: Path | None, *args, **kwargs) -> None:
        """Create a job that switches storage to `path`, or back to the default when None."""
        super().__init__(*args, **kwargs)
        self.target = path

    def body(self) -> None:
        """Validate and persist the chosen storage folder, then report the updated setup status."""
        with self.lock():
            config = ConfigFile(self.paths.config)
            env = os.environ if self.environ is None else self.environ

            if self.target is None or same_folder(self.target, self.paths.base):
                if env.get("BFME_STORAGE_DIR", "").strip():
                    # Override an environment variable explicitly so "Use default" takes effect.
                    config.save("BFME_STORAGE_DIR", "")
                else:
                    config.delete("BFME_STORAGE_DIR")

                self.paths.clear_storage_marker()
                self.emit(Log("Game environment location: default."))
            else:
                problem = validate_storage(
                    self.target,
                    environ=self.environ,
                    disallow_inside=(self.paths.base, self.paths.prefix),
                )

                if problem is not None:
                    if problem.fix:
                        self.emit(Fix("storage", problem.fix))

                    raise SetupError(problem.message)

                config.save("BFME_STORAGE_DIR", str(self.target))
                self.emit(Log(f"Game environment location: {self.target}."))

            self.paths = Paths.of(self.environ)
            self.paths.mark_storage()
            self.environment = GameEnvironment(self.paths)
            self.report_status()
            self.emit(Done())


class RepairJob(Job):
    """Repair the game environment without deleting installed games or user data."""

    def body(self) -> None:
        with self.lock():
            self.ensure_storage(probe=False)

            if not Proton(self.paths, self.config, environ=self.environ).end_session():
                self.emit(Warn(NO_WINE_SERVER))

            self.environment.clear_stale_markers(self)
            self.ensure_runner(probe=False)
            self.environment.repair(self, end_session=False)
            MenuShortcuts(self.paths, self.environ).sync(self.emit)
            self.finish("The game environment was repaired.")


class ResetJob(Job):
    """Delete the game environment, with every game and program in it."""

    def body(self) -> None:
        with self.lock():
            self.ensure_storage(probe=False)
            self.environment.reset(self)
            MenuShortcuts(self.paths, self.environ).sync(self.emit)


class StopSessionJob(Job):
    """End every program running in the game environment's Wine session."""

    def body(self) -> None:
        self.ensure_storage(probe=False)

        if not Proton(self.paths, self.config, environ=self.environ).end_session():
            self.emit(Warn(NO_WINE_SERVER))
            raise SetupError(NO_WINE_SERVER)

        self.emit(Log("Stopped all running programs."))
        self.emit(Done())


class OpenJob(Job):
    """Open a program and wait until it ends. What it needs first is done before: the AIO Launcher is installed if it is
    missing, and the Arena updated. The lock is held only while the game environment is got ready, not while the program
    runs."""

    def __init__(self, key: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.key = key

    def body(self) -> int:
        chosen = program(self.key)

        with self.lock():
            self.ensure_storage(probe=False)

            # The AIO Launcher and the Arena install themselves when they are opened.
            if not chosen.prepare_installs and not chosen.installed(self.paths):
                raise SetupError(f"{chosen.title} is not installed.")

            self.ensure_prefix(probe=False)
            chosen.prepare_to_open(self)

        return chosen.open(self)


class OpenGameJob(Job):
    """Start an installed game directly in the game environment and wait until it ends. The lock is held only while the
    game environment is got ready, not while the game runs."""

    def __init__(self, key: str, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.key = key

    def body(self) -> int:
        chosen = game(self.key)

        with self.lock():
            self.ensure_storage(probe=False)

            if not chosen.direct_launch:
                raise SetupError(f"{chosen.name} must be started from its own launcher.")

            if not chosen.installed(self.paths):
                raise SetupError(f"{chosen.name} is not installed.")

            self.ensure_prefix(probe=False)

        return chosen.open(self)


class Engine:
    """The jobs the window runs, each as (emit, cancel) -> exit status. The tests give the window a stand-in with the same
    methods (tests/fake_jobs.py)."""

    OK = OK
    FAILED = FAILED
    STOPPED = STOPPED

    def __init__(self, environ: dict[str, str] | None = None) -> None:
        self.environ = environ

    def status(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return StatusJob(emit, cancel, self.environ).run()

    def check(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return CheckJob(emit, cancel, self.environ).run()

    def sync_shortcuts(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return SyncShortcutsJob(emit, cancel, self.environ).run()

    def prepare(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return PrepareJob(emit, cancel, self.environ).run()

    def install(
        self, key: str, emit: Emit, cancel: threading.Event | None = None, *, aotr_zip: Path | None = None
    ) -> int:
        return InstallJob(key, emit, cancel, self.environ, aotr_zip=aotr_zip).run()

    def remove(self, key: str, emit: Emit, cancel: threading.Event | None = None) -> int:
        return RemoveJob(key, emit, cancel, self.environ).run()

    def switch_graphics(self, backend: str, emit: Emit, cancel: threading.Event | None = None) -> int:
        return SwitchGraphicsJob(backend, emit, cancel, self.environ).run()

    def change_option(self, option: str, value: str | int, emit: Emit, cancel: threading.Event | None = None) -> int:
        return ChangeOptionJob(option, value, emit, cancel, self.environ).run()

    def set_storage(self, path: Path | None, emit: Emit, cancel: threading.Event | None = None) -> int:
        """Run SetStorageJob to change or reset the game environment location."""
        return SetStorageJob(path, emit, cancel, self.environ).run()

    def repair(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return RepairJob(emit, cancel, self.environ).run()

    def reset(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return ResetJob(emit, cancel, self.environ).run()

    def stop_session(self, emit: Emit, cancel: threading.Event | None = None) -> int:
        return StopSessionJob(emit, cancel, self.environ).run()

    def open_program(self, key: str, emit: Emit, cancel: threading.Event | None = None) -> int:
        return OpenJob(key, emit, cancel, self.environ).run()

    def open_game(self, key: str, emit: Emit, cancel: threading.Event | None = None) -> int:
        return OpenGameJob(key, emit, cancel, self.environ).run()

    def ready_to_open(self, key: str) -> bool:
        """Whether a shortcut can start this program without the wizard: the game environment is ready and the program is
        in it."""
        paths = Paths.of(self.environ)
        return paths.storage_available and GameEnvironment(paths).ready() and program(key).installed(paths)

    def setup_complete(self) -> bool:
        job = StatusJob(lambda _event: None, None, self.environ)

        try:
            job.config = ConfigFile(job.paths.config).load(self.environ)
        except ConfigError:
            pass

        return job.setup_status().complete
