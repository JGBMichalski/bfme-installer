"""The diagnostics report that Settings copies, and log locations. No GTK.

The user's home folder path is redacted automatically, though logs can still hold other details, so the window still
tells players to check the report before sharing.
"""

from __future__ import annotations

import os
import platform
import re
from pathlib import Path

from ..control.model import SetupModel
from ..engine.config import DEFAULT_PROTONPATH, GPUS, Config, ConfigError, ConfigFile
from ..engine.events import SetupStatus
from ..engine.game_environment import GameEnvironment
from ..engine.games import GAMES
from ..engine.graphics import Graphics, GraphicsCards
from ..engine.logs import RunLogs
from ..engine.overlay_pattern import OverlayPattern
from ..engine.paths import Paths
from ..engine.programs import ARENA, EVERY_PROGRAM
from ..engine.proton import Proton
from ..engine.storage import fs_type


class Diagnostics:
    """What a bug report needs: the computer, where the setup stands, and the end of the latest logs."""

    LOG_LINES = 40
    # (title, log name) of the core logs always noted in the report
    LOGS = (("AIO Launcher", "aio-launcher"), ("Arena", "arena"), ("prefix creation", "prefix-create"))
    # (title, log name) of additional logs included only when present
    OPTIONAL_LOGS = (
        ("AIO Launcher setup", "aio-launcher-setup"),
        ("prefix settings", "prefix-settings"),
        ("Age of the Ring", "aotr"),
        ("Age of the Ring unpack", "aotr-unpack"),
        ("Age of the Ring install", "aotr-install"),
        ("Age of the Ring installer", "aotr-installer"),
        ("Workshop Studio", "workshop"),
        ("Mission Control", "mission-control"),
    )
    ARENA_GAME_KEYS = frozenset({"bfme1", "bfme2", "rotwk"})
    SENSITIVE_ENV_KEY = re.compile(
        r"(?:TOKEN|SECRET|PASS|KEY|AUTH|CRED|COOKIE|SESSION|PRIVATE|PROXY|OAUTH|JWT)",
        re.IGNORECASE,
    )
    CREDENTIAL_URL = re.compile(r"://[^/\s@]+:[^/\s@]+@")
    SENSITIVE_FILE_NAME = re.compile(
        r"(?:login|token|auth|cred|password|passwd|secret|session|account|cookie)",
        re.IGNORECASE,
    )
    WINE_ERROR_LINE = re.compile(r"(?:^|\s|[0-9a-fA-F]{4}:)err:")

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

    def _wine_errors(self, path: Path, lines: int | None = None) -> str:
        """The last Wine error lines (`err:`) in a log, or empty when none are found."""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

        errors = [line for line in text.splitlines() if self.WINE_ERROR_LINE.search(line)]

        if not errors:
            return ""

        return "\n".join(errors[-(lines or self.LOG_LINES) :])

    def _load_config(self) -> tuple[Config | None, str | None]:
        """Load active settings from config.env and the environment without raising."""
        try:
            if self.paths is not None:
                return ConfigFile(self.paths.config).load(self.environ), None

            return ConfigFile(self.log_dir / ".no-bfme-config.env").load(self.environ), None
        except ConfigError as error:
            return None, str(error)

    @classmethod
    def _format_extra_env(cls, extra_env: dict[str, str]) -> str:
        """Format extra environment entries while redacting any potentially sensitive values."""
        if not extra_env:
            return "none"

        parts = []

        for key, value in sorted(extra_env.items()):
            if cls.SENSITIVE_ENV_KEY.search(key) or cls.CREDENTIAL_URL.search(value):
                parts.append(f"{key}=<redacted>")
            else:
                parts.append(f"{key}={value}")

        return ", ".join(parts)

    def _config_lines(self, status: SetupStatus | None) -> list[str]:
        """Summary lines for the active configuration."""
        config, error = self._load_config()

        if status is not None and status.gpu != "auto":
            gpu = status.gpu
        elif config is not None:
            gpu = config.gpu
        elif status is not None:
            gpu = status.gpu
        else:
            gpu = "unknown"

        if status is not None and status.fps_counter:
            fps = "on"
        elif config is not None:
            fps = "on" if GameEnvironment.fps_counter_on(config) else "off"
        elif status is not None:
            fps = "on" if status.fps_counter else "off"
        else:
            fps = "unknown"

        if config is None:
            proton = "unknown"
            extra_env = "unknown"
        else:
            proton = f"{config.protonpath} (default)" if config.protonpath == DEFAULT_PROTONPATH else config.protonpath
            extra_env = self._format_extra_env(config.extra_env)

        lines = [
            f"GPU: {gpu}",
            f"FPS counter: {fps}",
            f"Proton: {proton}",
            f"Extra env: {extra_env}",
        ]

        if error is not None:
            lines.append(f"Config error: {error}")

        return lines

    @staticmethod
    def _find_entry(folder: Path, name: str, *, directory: bool = False) -> Path | None:
        """Find a direct child matching `name` (case-insensitively), skipping symlinks."""
        direct = folder / name

        if not direct.is_symlink() and (direct.is_dir() if directory else direct.is_file()):
            return direct

        wanted = name.lower()

        try:
            for entry in folder.iterdir():
                if entry.name.lower() == wanted and not entry.is_symlink():
                    if directory and entry.is_dir():
                        return entry
                    if not directory and entry.is_file():
                        return entry
        except OSError:
            return None

        return None

    def _arena_game_info(self) -> tuple[list[str], list[tuple[str, Path]]]:
        """For each installed Arena game, check dinput8.dll and locate arenaapilog.txt if present."""
        if self.paths is None or not self.paths.storage_available:
            return [], []

        dll_states: list[str] = []
        api_logs: list[tuple[str, Path]] = []

        for game in GAMES:
            if game.key not in self.ARENA_GAME_KEYS or not game.installed(self.paths):
                continue

            game_dir = game.game_dir(self.paths)
            has_dll = self._find_entry(game_dir, "dinput8.dll") is not None
            dll_states.append(f"{game.name} {'present' if has_dll else 'missing'}")
            api_log = self._find_entry(game_dir, "arenaapilog.txt")

            if api_log is not None:
                api_logs.append((game.name, api_log))

        return dll_states, api_logs

    def _newest_arena_error(self) -> Path | None:
        """The newest error file inside the Arena's Errors folder; never reads login, token, or credential files."""
        if self.paths is None or not self.paths.storage_available:
            return None

        arena_dir = ARENA.folder(self.paths)

        if not arena_dir.is_dir():
            return None

        error_dirs: list[Path] = []
        data_dir = self._find_entry(arena_dir, "Data", directory=True)

        if data_dir is not None:
            nested = self._find_entry(data_dir, "Errors", directory=True)

            if nested is not None:
                error_dirs.append(nested)

        direct = self._find_entry(arena_dir, "Errors", directory=True)

        if direct is not None:
            error_dirs.append(direct)

        newest: tuple[float, Path] | None = None

        for folder in error_dirs:
            try:
                entries = list(folder.iterdir())
            except OSError:
                continue

            for entry in entries:
                if entry.is_symlink() or not entry.is_file():
                    continue

                if entry.suffix.lower() not in (".txt", ".log"):
                    continue

                if self.SENSITIVE_FILE_NAME.search(entry.name):
                    continue

                try:
                    mtime = entry.stat().st_mtime
                except OSError:
                    continue

                if newest is None or mtime >= newest[0]:
                    newest = (mtime, entry)

        return newest[1] if newest is not None else None

    def _home_candidates(self) -> list[str]:
        """Home directory paths (including symlink-resolved paths) to redact, longest first."""
        raw: list[str] = []

        if self.environ is None:
            if os.environ.get("HOME"):
                raw.append(os.environ["HOME"])

            try:
                raw.append(str(Path.home()))
            except RuntimeError:
                pass
        elif self.environ.get("HOME"):
            raw.append(self.environ["HOME"])

        candidates: set[str] = set()

        for item in raw:
            cleaned = item.rstrip("/")

            if cleaned and cleaned != "/":
                candidates.add(cleaned)

                try:
                    resolved = os.path.realpath(cleaned).rstrip("/")
                except OSError:
                    resolved = ""

                if resolved and resolved != "/":
                    candidates.add(resolved)

        return sorted(candidates, key=len, reverse=True)

    def redact_home(self, text: str) -> str:
        """Replace the user's home folder path with '~' across the report."""
        for home in self._home_candidates():
            posix = re.compile(re.escape(home) + r"(?=$|[/\\:\s'\".,;)\]}])")
            text = posix.sub("~", text)
            win_home = home.replace("/", "\\")

            if win_home != home:
                win = re.compile(re.escape(win_home) + r"(?=$|[/\\:\s'\".,;)\]}])")
                text = win.sub(r"\\~", text)

        return text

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
            *self._config_lines(status),
        ]

        if system is None:
            gpu = status.gpu if status is not None else None
            system = self.system_lines(gpu=gpu)

        out += system

        if status is None:
            setup = ["prefix unknown", *(f"{each.key} unknown" for each in EVERY_PROGRAM)]
        else:
            setup = [f"prefix {'ready' if status.prefix_ready else 'missing'}"]

            for each in EVERY_PROGRAM:
                setup.append(f"{each.key} {'installed' if each.key in status.programs else 'missing'}")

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

        dll_states, api_logs = self._arena_game_info()

        if dll_states:
            out.append("Arena dinput8.dll: " + ", ".join(dll_states))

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

            if name == "arena":
                wine_errors = self._wine_errors(log)

                if wine_errors:
                    out.append("")
                    out.append(f"--- Arena Wine errors ({log.name}, last {self.LOG_LINES} lines) ---")
                    out.append(wine_errors)

        for title, name in self.OPTIONAL_LOGS:
            log = self.newest_log(name)

            if log is None:
                continue

            out.append("")
            out.append(f"--- latest {title} log ({log.name}, last {self.LOG_LINES} lines) ---")
            out.append(self.tail(log))

        for game_name, api_log in api_logs:
            out.append("")
            out.append(f"--- {game_name} arenaapilog.txt (last {self.LOG_LINES} lines) ---")
            out.append(self.tail(api_log))

        arena_error = self._newest_arena_error()

        if arena_error is not None:
            out.append("")
            out.append(f"--- latest Arena error file ({arena_error.name}, last {self.LOG_LINES} lines) ---")
            out.append(self.tail(arena_error))

        return self.redact_home("\n".join(out) + "\n")
