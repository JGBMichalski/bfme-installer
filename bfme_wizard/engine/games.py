"""The games in the game environment: where each one's files, settings and maps are. No GTK."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .errors import SetupError
from .events import Log
from .logs import RunLogs
from .paths import Paths

if TYPE_CHECKING:
    from .context import Context


@dataclass(frozen=True)
class Game:
    key: str
    name: str
    folder: str  # under drive_c
    user_data_folder: str  # under AppData/Roaming, made on the game's first start
    exe: str  # the game's program in its folder; a game counts as installed once it is there
    installed_by: str  # the key of the program that installs it
    maps_folder: str = "Maps"  # in the user-data folder
    direct_launch: bool = True  # False when the game must be started through its own launcher

    def game_dir(self, paths: Paths) -> Path:
        return paths.drive_c / self.folder

    def user_data(self, paths: Paths) -> Path:
        return paths.roaming / self.user_data_folder

    def installed(self, paths: Paths) -> bool:
        return (self.game_dir(paths) / self.exe).is_file()

    def has_folders(self, paths: Paths) -> bool:
        """Whether there is a game folder to open."""
        return self.game_dir(paths).is_dir()

    def maps_target(self, paths: Paths) -> Path:
        """First existing of: the maps folder, the user-data folder, the game folder."""
        user_data = self.user_data(paths)

        for path in (user_data / self.maps_folder, user_data, self.game_dir(paths)):
            if path.is_dir():
                return path

        return self.game_dir(paths)

    def logs(self, paths: Paths) -> RunLogs:
        return RunLogs(paths.logs, self.key)

    def open(self, ctx: Context) -> int:
        """Run the game from its own folder and wait until it ends. Its output goes to a log of its own. Returns its
        exit status."""
        folder = self.game_dir(ctx.paths)
        exe = folder / self.exe
        logs = self.logs(ctx.paths)
        log = logs.new()
        ctx.emit(Log(f"Starting {self.name}. Log: {log}"))

        with open(log, "w", encoding="utf-8") as out:
            code = ctx.proton.run([str(exe)], inprefix=True, output=out, cwd=folder)

        logs.remove_old()

        return code


# Every game, in order: the three the AIO Launcher installs, then Age of the Ring's own copies of them in
# C:\AgeoftheRing. Age of the Ring keeps its settings and maps in AppData\Roaming\Age of the Ring, in a lowercase "maps"
# folder its launcher makes.
GAMES: tuple[Game, ...] = (
    Game(
        key="bfme1",
        name="BFME",
        folder="BFME1",
        user_data_folder="My Battle for Middle-earth Files",
        exe="lotrbfme.exe",
        installed_by="aio-launcher",
    ),
    Game(
        key="bfme2",
        name="BFME 2",
        folder="BFME2",
        user_data_folder="My Battle for Middle-earth II Files",
        exe="lotrbfme2.exe",
        installed_by="aio-launcher",
    ),
    Game(
        key="rotwk",
        name="Rise of the Witch-king",
        folder="RotWK",
        user_data_folder="My Rise of the Witch-king Files",
        exe="lotrbfme2ep1.exe",
        installed_by="aio-launcher",
    ),
    Game(
        key="aotr-games",
        name="Age of the Ring",
        folder="AgeoftheRing",
        user_data_folder="Age of the Ring",
        exe="AotR_Launcher.exe",
        installed_by="aotr",
        maps_folder="maps",
        direct_launch=False,
    ),
)


def game(key: str) -> Game:
    """The game with this key."""
    for each in GAMES:
        if each.key == key:
            return each

    raise SetupError(f"Unknown game: {key}.")
