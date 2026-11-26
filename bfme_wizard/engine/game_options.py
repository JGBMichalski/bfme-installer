"""A game's Options.ini: reading it and changing single entries. No GTK."""

from __future__ import annotations

import re
from pathlib import Path

from .errors import SetupError
from .games import Game
from .paths import Paths


class GameOptions:
    """The Options.ini in a game's user-data folder, a list of `Name = value` lines. The game writes it in full on exit and
    keeps entries it does not know, so one set here stays."""

    FILE = "Options.ini"
    NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
    # The entries worth a quick pick: (name, what it is). Any other name can be typed in.
    SUGGESTED = (
        ("Resolution", "Screen size, like 1920 1080"),
        ("TextureReduction", "Texture quality"),
        ("MaxParticleCount", "How many particles are drawn"),
        ("FPSLimit", "Cap the frame rate (yes or no)"),
        ("AllHealthBars", "Always show health bars (yes or no)"),
        ("ExtraAnimations", "More unit animations (yes or no)"),
        ("ScrollFactor", "Camera scroll speed"),
    )

    def __init__(self, paths: Paths, game: Game) -> None:
        self.file = game.user_data(paths) / self.FILE

    def read(self) -> dict[str, str]:
        """Every entry, as written. Empty when there is no file."""
        entries = {}

        try:
            lines = self.file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return entries

        for line in lines:
            name, sep, value = line.partition("=")

            if sep:
                entries[name.strip()] = value.strip()

        return entries

    def set(self, name: str, value: str) -> None:
        """Set one entry and keep the rest of the file as it is. The file is made when it is missing."""
        name = name.strip()
        value = value.strip()

        if not self.NAME.match(name):
            raise SetupError(f"'{name}' is not a valid option name.")

        if not value or "\n" in value or "\r" in value:
            raise SetupError(f"{name} needs a value on one line.")

        try:
            lines = self.file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []

        found = False

        for index, line in enumerate(lines):
            if line.partition("=")[0].strip().lower() == name.lower() and "=" in line:
                lines[index] = f"{line.partition('=')[0].strip()} = {value}"
                found = True

        if not found:
            lines.append(f"{name} = {value}")

        self._write(self.file, "\n".join(lines) + "\n")

    @staticmethod
    def _write(file: Path, text: str) -> None:
        """Write `text` to `file`, creating the parent folder if needed. Atomically, so the file is never half-written."""
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            tmp = file.with_name(file.name + ".bfme-new")
            tmp.write_text(text, encoding="utf-8", newline="\r\n")
            tmp.replace(file)
        except OSError as error:
            raise SetupError(f"Could not write {file}: {error}") from error
