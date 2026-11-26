"""Where everything lives: the data folder and the game environment (prefix). Each program and game knows its own files
(engine/programs/, engine/games.py)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .config import ConfigFile
from .storage import STORAGE_MARKER, same_folder


@dataclass(frozen=True)
class Paths:
    base: Path
    custom_storage: Path | None = None

    # Recorded in `base` whenever a custom storage folder has been initialized with a `.bfme-storage` marker on disk,
    # so an empty unmounted fstab mount point is detected as disconnected rather than a fresh empty folder.
    STORAGE_MARKER_RECORD = ".bfme-storage-expected"

    @classmethod
    def of(cls, environ: dict[str, str] | None = None) -> Paths:
        """The paths of this app's data folder and, if configured, its custom storage folder."""
        base = cls.data_dir(environ)
        return cls(base, cls._configured_storage(base, environ))

    @staticmethod
    def _configured_storage(base: Path, environ: dict[str, str] | None = None) -> Path | None:
        """BFME_STORAGE_DIR from config.env (winning over the environment), or None when using the default folder."""
        env = os.environ if environ is None else environ
        raw = env.get("BFME_STORAGE_DIR", "")

        try:
            saved = ConfigFile(base / "config.env").read()
        except (OSError, UnicodeDecodeError):
            saved = {}

        if "BFME_STORAGE_DIR" in saved:
            raw = saved["BFME_STORAGE_DIR"]

        raw = raw.strip()

        if not raw or "\n" in raw or "\r" in raw:
            return None

        chosen = Path(raw)

        if not chosen.is_absolute() or same_folder(chosen, base):
            return None

        return chosen

    @staticmethod
    def data_dir(environ: dict[str, str] | None = None) -> Path:
        """BFME_HOME, else XDG_DATA_HOME/bfme-installer. In the Flatpak XDG_DATA_HOME is the app's own data folder."""
        env = os.environ if environ is None else environ

        if env.get("BFME_HOME"):
            return Path(env["BFME_HOME"])

        if env.get("XDG_DATA_HOME"):
            base = Path(env["XDG_DATA_HOME"])
        else:
            base = Path(env.get("HOME") or Path.home()) / ".local/share"

        return base / "bfme-installer"

    @staticmethod
    def menu_dir(environ: dict[str, str] | None = None) -> Path:
        """The host's menu folder. The Flatpak's own XDG_DATA_HOME is not the host's, so this ignores it."""
        env = os.environ if environ is None else environ
        return Path(env.get("HOME") or Path.home()) / ".local/share/applications"

    @property
    def storage(self) -> Path:
        """Where the game environment and downloads live: the custom folder if set, else the app's data folder."""
        return self.custom_storage if self.custom_storage is not None else self.base

    @property
    def has_custom_storage(self) -> bool:
        """Whether the game environment and downloads live outside the app's default data folder."""
        return self.custom_storage is not None and not same_folder(self.custom_storage, self.base)

    def _expects_storage_marker(self) -> bool:
        """Whether a `.bfme-storage` marker was written inside the current custom storage folder."""
        record = self.base / self.STORAGE_MARKER_RECORD

        try:
            recorded = record.read_text(encoding="utf-8").strip()
        except OSError:
            return False

        return bool(recorded) and same_folder(Path(recorded), self.storage)

    def mark_storage(self) -> None:
        """Write the marker inside a custom storage folder and record it in `base`."""
        if not self.has_custom_storage:
            return

        (self.storage / STORAGE_MARKER).touch()
        self.base.mkdir(parents=True, exist_ok=True)
        (self.base / self.STORAGE_MARKER_RECORD).write_text(f"{self.storage}\n", encoding="utf-8")

    def clear_storage_marker(self) -> None:
        """Forget any recorded custom storage marker (when switching back to the default location)."""
        try:
            (self.base / self.STORAGE_MARKER_RECORD).unlink(missing_ok=True)
        except OSError:
            pass

    @property
    def storage_available(self) -> bool:
        """Whether the storage folder is reachable. The default folder is created on demand; a custom one must exist
        and, once initialized, still contain its marker or `prefix/` (catching empty unmounted mount points)."""
        if not self.has_custom_storage:
            return True

        if not self.storage.is_dir():
            return False

        if self._expects_storage_marker():
            return (self.storage / STORAGE_MARKER).is_file() or self.prefix.is_dir()

        return True

    @property
    def config(self) -> Path:
        return self.base / "config.env"

    @property
    def downloads(self) -> Path:
        return self.storage / "downloads"

    @property
    def logs(self) -> Path:
        return self.base / "logs"

    @property
    def prefix(self) -> Path:
        return self.storage / "prefix"

    @property
    def drive_c(self) -> Path:
        return self.prefix / "drive_c"

    @property
    def roaming(self) -> Path:
        return self.drive_c / "users/steamuser/AppData/Roaming"  # Proton always names the user steamuser
