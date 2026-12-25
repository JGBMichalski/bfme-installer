"""What a job reports while it runs. The wizard shows each event as it arrives."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Log:
    """A line for the log the player can copy."""

    text: str


@dataclass(frozen=True)
class Step:
    id: str
    status: str  # start | done | skip


@dataclass(frozen=True)
class Progress:
    percent: int | None
    done_bytes: int | None = None
    total_bytes: int | None = None


@dataclass(frozen=True)
class Speed:
    """How fast a download goes."""

    bytes_per_second: int


@dataclass(frozen=True)
class Check:
    id: str
    level: str  # ok | warn | fail
    message: str


@dataclass(frozen=True)
class Fix:
    check_id: str
    command: str


@dataclass(frozen=True)
class Warn:
    message: str


@dataclass(frozen=True)
class Error:
    step: str | None
    message: str


@dataclass(frozen=True)
class Cancelled:
    pass


@dataclass(frozen=True)
class Done:
    pass


@dataclass(frozen=True)
class SetupStatus:
    """Where the setup stands. Every job that changes it ends by reporting it."""

    prefix_ready: bool = False
    programs: frozenset[str] = field(default_factory=frozenset)  # the keys of the installed programs and tools
    games: frozenset[str] = field(default_factory=frozenset)  # the keys of the installed games
    # The game environment is ready and holds at least one program; the tools do not count.
    complete: bool = False
    graphics: str = "vulkan"
    gpu: str = "auto"
    fps_counter: bool = False
    graphics_cards: int = 1  # the window offers the choice of card only on a computer that has more than one
    storage_path: str = ""  # custom folder for the game environment and downloads; empty means the default folder
    storage_available: bool = True  # False when a custom storage folder is missing or its drive is disconnected
    storage_free_gb: int | None = None  # whole gigabytes free where storage lives, computed off the main thread


Event = Log | Step | Progress | Speed | Check | Fix | Warn | Error | Cancelled | Done | SetupStatus
Emit = Callable[[Event], None]


def report_speed(emit: Emit) -> Callable[[int], None]:
    """A download's on_speed that reports each measurement as a Speed event."""

    def on_speed(bytes_per_second: int) -> None:
        emit(Speed(bytes_per_second))

    return on_speed


def report_progress(emit: Emit) -> Callable[[int], None]:
    """A step's on_progress that reports each percentage as a Progress event."""

    def on_progress(percent: int) -> None:
        emit(Progress(percent))

    return on_progress


def report_transfer(emit: Emit) -> Callable[[int, int | None], None]:
    """A download's on_transfer that reports transferred bytes and total size as a Progress event."""

    def on_transfer(done_bytes: int, total_bytes: int | None) -> None:
        percent = min(100, done_bytes * 100 // total_bytes) if total_bytes else None
        emit(Progress(percent, done_bytes=done_bytes, total_bytes=total_bytes))

    return on_transfer
