"""Proton: getting the pinned build, and running Windows programs in the game environment through umu."""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import threading
from pathlib import Path
from typing import IO

from .config import DEFAULT_PROTONPATH, Config
from .download import Download, Progress
from .errors import JobCancelled, SetupError
from .events import Emit, Log, report_speed, report_transfer
from .graphics import GraphicsCards
from .paths import Paths
from .processes import track_process

NO_WINE_SERVER = (
    "Could not find the Wine server to close the programs in the game environment. Close any that are still open."
)


class Proton:
    """The Proton that runs the programs of one game environment, with the player's settings.

    `path` is PROTONPATH for umu. By default it is our copy of the pinned Proton once it is there; any other BFME_PROTONPATH
    is passed as it is.
    """

    URL = (
        f"https://github.com/Open-Wine-Components/umu-proton/releases/download/"
        f"{DEFAULT_PROTONPATH}/{DEFAULT_PROTONPATH}.tar.gz"
    )
    SHA256 = "62e99e029a18fa313e6fa63d42390918101730a940e3491c54d9d58cab887c69"
    D3D_DLLS = "d3d8,d3d9,d3d10core,d3d11,dxgi"
    NVIDIA_OFFLOAD = {
        "__NV_PRIME_RENDER_OFFLOAD": "1",
        "__GLX_VENDOR_LIBRARY_NAME": "nvidia",
        "__VK_LAYER_NV_optimus": "NVIDIA_only",
    }
    POLL_SEC = 0.1
    TERMINATE_TIMEOUT_SEC = 5.0

    def __init__(
        self,
        paths: Paths,
        config: Config,
        path: str | None = None,
        environ: dict[str, str] | None = None,
        cards: GraphicsCards | None = None,
    ) -> None:
        self.paths = paths
        self.config = config
        self._path = path
        self.environ = environ
        self._cards = cards

    @property
    def cards(self) -> GraphicsCards:
        """The graphics cards of this computer, read once per Proton instance."""
        if self._cards is None:
            self._cards = GraphicsCards()

        return self._cards

    @property
    def folder(self) -> Path:
        """Where our own copy of the pinned Proton goes."""
        return self.paths.base / "proton" / DEFAULT_PROTONPATH

    @property
    def chosen_path(self) -> str | None:
        """The path given when it was made, if any."""
        return self._path

    @property
    def path(self) -> str:
        if self._path is not None:
            return self._path

        if self.config.protonpath == DEFAULT_PROTONPATH and self.folder.is_dir():
            return str(self.folder)

        return self.config.protonpath

    def _environ(self) -> dict[str, str]:
        return dict(os.environ if self.environ is None else self.environ)

    def ensure(
        self,
        on_progress: Progress | None = None,
        cancel: threading.Event | None = None,
        emit: Emit | None = None,
        url: str | None = None,
        sha256: str | None = None,
    ) -> str:
        """Download and unpack the pinned Proton if it is missing. Returns PROTONPATH for umu."""
        if self._path is not None or self.config.protonpath != DEFAULT_PROTONPATH:
            return self.path

        target = self.folder

        if (target / "toolmanifest.vdf").is_file():
            return str(target)

        tarball = self.paths.downloads / f"{DEFAULT_PROTONPATH}.tar.gz"
        on_speed = None
        on_transfer = None

        if emit is not None:
            emit(Log(f"Downloading {tarball.name}."))
            on_speed = report_speed(emit)
            if on_progress is not None:
                on_transfer = report_transfer(emit)

        Download(
            url or self.URL,
            tarball,
            None if on_transfer is not None else on_progress,
            cancel,
            on_speed,
            on_transfer=on_transfer,
        ).run()
        Download.verify_sha256(tarball, sha256 or self.SHA256, cancel=cancel, on_progress=on_progress)

        if cancel is not None and cancel.is_set():
            raise JobCancelled()

        # Unpack beside the final place and rename when done, so an interrupted unpack cannot leave a Proton that looks
        # installed but is missing files.
        tmp = target.parent / ".extracting"
        shutil.rmtree(target, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)

        try:
            try:
                with tarfile.open(tarball) as archive:
                    archive.extractall(tmp, members=self._cancellable_members(archive, cancel), filter="tar")
            except (tarfile.TarError, OSError) as error:
                raise SetupError("Proton could not be unpacked. Try again.") from error

            unpacked = tmp / DEFAULT_PROTONPATH

            if not (unpacked / "toolmanifest.vdf").is_file():
                raise SetupError(f"Proton was not found after extracting {tarball}.")

            unpacked.rename(target)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        tarball.unlink()

        return str(target)

    @staticmethod
    def _cancellable_members(archive: tarfile.TarFile, cancel: threading.Event | None):
        """Yield tar archive members one at a time, raising JobCancelled if `cancel` is set."""
        for member in archive:
            if cancel is not None and cancel.is_set():
                raise JobCancelled()
            yield member

        if cancel is not None and cancel.is_set():
            raise JobCancelled()

    @classmethod
    def _dedicated_card(cls, env: dict[str, str], cards: GraphicsCards) -> None:
        """Send the programs to the dedicated card: NVIDIA PRIME render offload when an NVIDIA card is present,
        otherwise Mesa's DRI_PRIME (and Vulkan device selection when a discrete Mesa PCI ID is known)."""
        if cards.has_nvidia:
            env.update(cls.NVIDIA_OFFLOAD)
            return

        env["DRI_PRIME"] = "1"
        dedicated = cards.dedicated_mesa

        if dedicated is not None and dedicated.pci_id is not None:
            env["MESA_VK_DEVICE_SELECT"] = f"{dedicated.pci_id}!"

    @classmethod
    def _integrated_card(cls, env: dict[str, str], cards: GraphicsCards) -> None:
        """Keep the programs on the built-in card: hide NVIDIA when present, disable DRI_PRIME, and pin the
        integrated Mesa GPU for Vulkan when its PCI ID is known."""
        if cards.has_nvidia:
            env["__VK_LAYER_NV_optimus"] = "non_NVIDIA_only"
            env["__GLX_VENDOR_LIBRARY_NAME"] = "mesa"

        env["DRI_PRIME"] = "0"
        integrated = cards.integrated_mesa

        if integrated is not None and integrated.pci_id is not None:
            env["MESA_VK_DEVICE_SELECT"] = f"{integrated.pci_id}!"

    @classmethod
    def gpu_env_for(cls, gpu: str, cards: GraphicsCards | None = None) -> dict[str, str]:
        """Environment variables for a GPU selection (`auto`, `dedicated`, or `integrated`)."""
        detected = cards if cards is not None else GraphicsCards()
        env: dict[str, str] = {}

        if gpu == "dedicated":
            cls._dedicated_card(env, detected)
        elif gpu == "integrated":
            cls._integrated_card(env, detected)
        elif detected.nvidia_offload:
            env.update(cls.NVIDIA_OFFLOAD)

        return env

    def gpu_env(self) -> dict[str, str]:
        """Environment variables for this Proton's GPU selection."""
        return self.gpu_env_for(self.config.gpu, self.cards)

    def _dxvk_config(self, env: dict[str, str]) -> str:
        """DXVK's settings for the games. Any the player set in DXVK_CONFIG come after, so theirs win."""
        # DXVK has this for BFME 2 and Rise of the Witch-king against slowdowns, but matches only their retail folder
        # names. The AIO Launcher and Age of the Ring install them elsewhere (C:\BFME2, C:\RotWK, C:\AgeoftheRing).
        settings = ["d3d9.cachedWriteOnlyBuffers = True"]

        if env.get("DXVK_CONFIG"):
            settings.append(env["DXVK_CONFIG"])

        return "; ".join(settings)

    def env(self, inprefix: bool, default_env: dict[str, str] | None = None) -> dict[str, str]:
        """The environment umu runs a program with."""
        env = self._environ()

        if default_env:
            for key, value in default_env.items():
                env.setdefault(key, value)

        env["WINEPREFIX"] = str(self.paths.prefix)
        env["DXVK_STATE_CACHE_PATH"] = str(self.paths.base / "dxvk-cache")
        env.update(self.gpu_env())

        env["DXVK_CONFIG"] = self._dxvk_config(env)

        env["PROTONPATH"] = self.path
        env["GAMEID"] = "0"

        # runinprefix stops umu from waiting for another Wine session. Do not use it on the first start.
        if inprefix:
            env["PROTON_VERB"] = "runinprefix"

        if self.config.graphics == "opengl":
            # Proton copies Wine's builtin Direct3D DLLs into the prefix instead of DXVK's. The old GL renderer is what
            # older cards (Intel HD 4600, say) handle better than Vulkan.
            env["PROTON_USE_WINED3D"] = "1"
            env.setdefault("WINE_D3D_CONFIG", "renderer=gl")

            # The registry says the same, but an override in the environment also covers a prefix made before this choice.
            # d3d9 is the game environment's copy of Wine's, which has what the Arena's in-game overlay looks for
            # (GameEnvironment.put_d3d9), with Wine's builtin as the fallback.
            if self.d3d9("i386") is None:
                overrides = f"{self.D3D_DLLS}=b"
            else:
                overrides = "d3d8,d3d10core,d3d11,dxgi=b;d3d9=n,b"

            if env.get("WINEDLLOVERRIDES"):
                overrides += ";" + env["WINEDLLOVERRIDES"]

            env["WINEDLLOVERRIDES"] = overrides

        env.update(self.config.extra_env)

        return env

    def umu_run(self) -> str:
        """The umu-run the Flatpak ships."""
        found = shutil.which("umu-run")

        if found is None:
            raise SetupError("umu-run was not found.")

        return found

    def start(
        self,
        args: list[str],
        inprefix: bool,
        output: IO | None = None,
        cwd: Path | None = None,
        default_env: dict[str, str] | None = None,
    ) -> subprocess.Popen:
        """Start a program in the game environment, in folder `cwd` if given. Its output goes to `output` (a log file),
        else nowhere."""
        (self.paths.base / "dxvk-cache").mkdir(parents=True, exist_ok=True)
        env = self.env(inprefix, default_env=default_env)
        sink = output if output is not None else subprocess.DEVNULL

        return subprocess.Popen(
            [self.umu_run(), *args], env=env, stdout=sink, stderr=sink, stdin=subprocess.DEVNULL, cwd=cwd
        )

    def run(
        self,
        args: list[str],
        inprefix: bool,
        output: IO | None = None,
        cwd: Path | None = None,
        cancel: threading.Event | None = None,
        default_env: dict[str, str] | None = None,
    ) -> int:
        """Run a program in the game environment and wait for it. Returns its exit status."""
        if cancel is not None and cancel.is_set():
            raise JobCancelled()

        process = self.start(args, inprefix, output, cwd, default_env=default_env)

        if cancel is None:
            return process.wait()

        with track_process(cancel, process, lambda: self.stop_session(timeout=2)):
            while True:
                if cancel.is_set():
                    self._cancel_process(process)
                    raise JobCancelled()

                try:
                    return process.wait(timeout=self.POLL_SEC)
                except subprocess.TimeoutExpired:
                    continue

    def _cancel_process(self, process: subprocess.Popen) -> None:
        """Terminate a running Proton process, end its Wine session, and wait briefly for it to exit."""
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

        self.stop_session(timeout=self.TERMINATE_TIMEOUT_SEC)

        if process.poll() is None:
            try:
                process.wait(timeout=self.TERMINATE_TIMEOUT_SEC)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                    process.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass

    def _folders(self) -> list[Path]:
        """Where this Proton may be: at its path, or where umu keeps the Protons it downloads."""
        env = self._environ()
        data_home = env.get("XDG_DATA_HOME") or os.path.join(env.get("HOME", ""), ".local/share")
        return [Path(self.path), Path(data_home) / "umu/compatibilitytools" / self.path]

    def wineserver(self) -> Path | None:
        """Proton's Wine server."""
        for folder in self._folders():
            candidate = folder / "files/bin/wineserver"

            if os.access(candidate, os.X_OK):
                return candidate

        return None

    def d3d9(self, arch: str) -> Path | None:
        """Proton's own d3d9.dll for the chosen graphics and an architecture (i386 or x86_64): DXVK's for Vulkan, Wine's
        for OpenGL. None when it is not where Proton 8 and later keep it."""
        folder = "wine/dxvk" if self.config.graphics == "vulkan" else "wine"

        for proton in self._folders():
            candidate = proton / "files/lib" / folder / f"{arch}-windows/d3d9.dll"

            if candidate.is_file():
                return candidate

        return None

    def stop_session(self, timeout: float = 20) -> bool:
        """End every program in the Wine session and wait until it has saved and exited. False without a Wine server."""
        server = self.wineserver()

        if server is None:
            return False

        env = self._environ()
        env["WINEPREFIX"] = str(self.paths.prefix)
        quiet = {"env": env, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "check": False}

        subprocess.run([str(server), "-k"], **quiet)

        try:
            subprocess.run([str(server), "-w"], timeout=timeout, **quiet)
        except subprocess.TimeoutExpired:
            pass

        return True

    def end_session(self) -> bool:
        """End every program in the game environment. A program still open would lose its files under it, and Wine would
        write its registry back afterwards. False when there is a game environment but no Wine server to end it with."""
        if not self.paths.prefix.is_dir():
            return True

        return self.stop_session()
