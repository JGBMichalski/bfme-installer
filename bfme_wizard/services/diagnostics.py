"""The diagnostics report that Settings copies, and log locations. No GTK.

The report can contain the home folder and user name, so the window tells players to check it before sharing.
"""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path

from ..control.model import SetupModel
from ..engine.config import GPUS, ConfigError, ConfigFile
from ..engine.games import GAMES
from ..engine.graphics import Graphics, GraphicsCards
from ..engine.logs import RunLogs
from ..engine.overlay_pattern import OverlayPattern
from ..engine.paths import Paths
from ..engine.proton import Proton
from ..engine.storage import fs_type


class Diagnostics:
    """What a bug report needs: the computer, where the setup stands, and the end of the latest logs."""

    LOG_LINES = 40
    # (title, log name) of the logs the report ends with
    LOGS = (("AIO Launcher", "aio-launcher"), ("Arena", "arena"), ("prefix creation", "prefix-create"))

    def __init__(self, log_dir: Path, environ: dict[str, str] | None = None, paths: Paths | None = None) -> None:
        self.log_dir = log_dir
        self.environ = environ
        self.paths = paths

    def newest_log(self, name: str) -> Path | None:
        """The most recent '<name>-<date>-<time>.log', or else the plain '<name>.log'."""
        started = RunLogs(self.log_dir, name).started()

        if started:
            return started[0]

        plain = self.log_dir / f"{name}.log"

        if plain.is_file():
            return plain

        return None

    def any_log(self) -> Path | None:
        """A file in the logs folder to reveal in a file manager; None without logs."""
        if not self.log_dir.is_dir():
            return None

        newest = None

        for log in self.log_dir.glob("*.log"):
            if newest is None or log.stat().st_mtime >= newest.stat().st_mtime:
                newest = log

        return newest

    def tail(self, path: Path, lines: int | None = None) -> str:
        """The last lines of a log."""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            return f"(could not read: {error})"

        return "\n".join(text.splitlines()[-(lines or self.LOG_LINES) :])

    def _os_name(self) -> str:
        """The distribution's name. In the Flatpak the host's file says more than the runtime's."""
        for path in ("/run/host/os-release", "/etc/os-release"):
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            for line in text.splitlines():
                if line.startswith("PRETTY_NAME="):
                    return line.partition("=")[2].strip().strip('"')

        return "unknown"

    def _nvidia_driver(self) -> str | None:
        """The NVIDIA kernel driver's version, or None without one."""
        try:
            text = Path("/proc/driver/nvidia/version").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

        match = re.search(r"Kernel Module(?: for \S+)?\s+(\d[\d.]*)", text)

        if match is None:
            return None

        return match.group(1)

    def _configured_gpu(self) -> str:
        """The player's configured GPU selection, or 'auto' when unset or unreadable."""
        if self.paths is not None:
            try:
                return ConfigFile(self.paths.config).load(self.environ).gpu
            except ConfigError:
                return "auto"

        env = os.environ if self.environ is None else self.environ
        gpu = env.get("BFME_GPU") or "auto"
        return gpu if gpu in GPUS else "auto"

    def _vulkan(self, cards: GraphicsCards | None = None, gpu: str | None = None) -> str:
        selected = self._configured_gpu() if gpu is None else gpu
        gpu_env = Proton.gpu_env_for(selected, cards)
        backend, why = Graphics.probe(gpu_env)

        if backend == "unknown":
            return why

        suits = "Vulkan" if backend == "vulkan" else "OpenGL"
        return f"{why} (suits {suits})"

    def _session(self, env) -> str:
        if env.get("XDG_SESSION_TYPE"):
            return env["XDG_SESSION_TYPE"]

        if env.get("WAYLAND_DISPLAY"):
            return "wayland"

        if env.get("DISPLAY"):
            return "x11"

        return "unknown"

    @staticmethod
    def _storage_line(paths: Paths) -> str:
        """Where the game environment lives, and its filesystem type when custom."""
        if not paths.has_custom_storage:
            return "default"

        if not paths.storage_available:
            return f"{paths.storage} (not connected)"

        kind = fs_type(paths.storage)

        if kind:
            return f"{paths.storage} ({kind})"

        return str(paths.storage)

    def system_lines(self, gpu: str | None = None) -> list[str]:
        """What a bug report about the display, the graphics or the window needs to know about the computer.

        The window mode and click-offset problems depend on the session (X11 or Wayland) and the desktop; the graphics
        ones on the card and driver. Each line says "unknown" or "none" rather than being left out, so a missing fact is
        visible.
        """
        env = os.environ if self.environ is None else self.environ
        lines = [
            f"System: {self._os_name()}, kernel {platform.release()}",
            f"Desktop: {env.get('XDG_CURRENT_DESKTOP') or 'unknown'}, {self._session(env)} session",
        ]
        cards = GraphicsCards()

        for card in cards.names:
            lines.append(f"Graphics card: {card}")

        if not cards.names:
            lines.append("Graphics card: unknown")

        lines.append(f"NVIDIA driver: {self._nvidia_driver() or 'none'}")
        lines.append(f"Vulkan: {self._vulkan(cards=cards, gpu=gpu)}")
        return lines

    def report(self, version: str, model: SetupModel, system: list[str] | None = None) -> str:
        status = model.status
        graphics = "unknown"
        runner = "unknown"

        if status is not None:
            graphics = model.graphics_label
            runner = "proton"

        out = [
            "BFME Installer diagnostics",
            f"Version: {version}",
            f"Runner: {runner}",
            f"Graphics: {graphics}",
        ]

        if system is None:
            gpu = status.gpu if status is not None else None
            system = self.system_lines(gpu=gpu)

        out += system

        if status is None:
            setup = ["prefix unknown", "aio-launcher unknown", "arena unknown"]
        else:
            setup = [f"prefix {'ready' if status.prefix_ready else 'missing'}"]

            for key in ("aio-launcher", "arena"):
                setup.append(f"{key} {'installed' if key in status.programs else 'missing'}")

        out.append("Setup: " + ", ".join(setup))

        games = []

        for game in GAMES:
            if status is None:
                games.append(f"{game.name} unknown")
            elif game.key in status.games:
                games.append(f"{game.name} installed")
            else:
                games.append(f"{game.name} missing")

        out.append("Games: " + ", ".join(games))
        overlay = "unknown"

        if self.paths is not None:
            if not self.paths.storage_available:
                overlay = "unknown (storage not connected)"
            else:
                overlay = OverlayPattern(self.paths).state()

        out.append(f"Arena overlay: {overlay}")

        if self.paths is not None:
            out.append(f"Storage: {self._storage_line(self.paths)}")

        out += ["", "System checks:"]

        if model.checks:
            marks = {"ok": "ok", "warn": "warning", "fail": "FAILED"}

            for _cid, level, message, fix in model.check_rows:
                out.append(f"  [{marks[level]}] {message}")

                if fix:
                    out.append(f"      fix: {fix}")
        else:
            out.append("  (not run yet)")

        for title, name in self.LOGS:
            log = self.newest_log(name)
            out.append("")

            if log is None:
                out.append(f"--- no {title} log ---")
                continue

            out.append(f"--- latest {title} log ({log.name}, last {self.LOG_LINES} lines) ---")
            out.append(self.tail(log))

        return "\n".join(out) + "\n"
