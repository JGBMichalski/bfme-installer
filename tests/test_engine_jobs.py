"""engine.jobs: each job's events, written out as status lines."""

import hashlib
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from bfme_wizard.engine import jobs as engine_jobs
from bfme_wizard.engine import system_check as doctor
from bfme_wizard.engine.download import Download
from bfme_wizard.engine.errors import SetupError
from bfme_wizard.engine.events import (
    Cancelled,
    Check,
    Done,
    Error,
    Fix,
    Log,
    Progress,
    SetupStatus,
    Speed,
    Step,
    Warn,
)
from bfme_wizard.engine.games import Game, game
from bfme_wizard.engine.graphics import Graphics
from bfme_wizard.engine.jobs import Engine
from bfme_wizard.engine.lock import SetupLock
from bfme_wizard.engine.menu_shortcuts import MenuShortcuts
from bfme_wizard.engine.overlay_pattern import OverlayPattern
from bfme_wizard.engine.paths import Paths
from bfme_wizard.engine.programs import (
    AIO_LAUNCHER,
    AOTR,
    ARENA,
    AgeOfTheRing,
    AioLauncher,
    Arena,
    MissionControl,
    WorkshopStudio,
    program,
)
from bfme_wizard.engine.proton import Proton
from bfme_wizard.engine.system_check import SystemCheck
from tests.fake_dll import IMAGE_BASE, fake_dxvk, fake_wine_d3d9, load, overlay_hooks
from tests.helpers import status

SEVENZIP = shutil.which("7zz") or shutil.which("7z") or shutil.which("7za")
needs_7zip = pytest.mark.skipif(SEVENZIP is None, reason="7-Zip is needed to read the Age of the Ring download")

# Makes the prefix on the first start, and installs the AIO Launcher and Age of the Ring when their installers run.
FAKE_UMU = r"""#!/bin/sh
case "${1:-}" in
  "") mkdir -p "$WINEPREFIX/drive_c/windows" "$WINEPREFIX/drive_c/users/steamuser" ;;
  *AllInOneLauncherSetup.exe)
      d="$WINEPREFIX/drive_c/users/steamuser/AppData/Roaming/BFME All In One Launcher"
      mkdir -p "$d"; printf 'aio-launcher' > "$d/AllInOneLauncher.exe" ;;
  *AotR_Standalone*Installer.exe)
      mkdir -p "$WINEPREFIX/drive_c/AgeoftheRing"; printf 'aotr' > "$WINEPREFIX/drive_c/AgeoftheRing/AotR_Launcher.exe" ;;
esac
echo "umu $*" >> "$UMU_LOG"
exit 0
"""


def executable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


jobs = Engine()


class World:
    """Everything a job needs, faked."""

    def __init__(self, tmp_path, monkeypatch, file_server):
        self.tmp = tmp_path
        self.paths = Paths(tmp_path / "data")
        bin_dir = tmp_path / "bin"
        executable(bin_dir / "umu-run", FAKE_UMU)
        executable(bin_dir / "lspci", "#!/bin/sh\n")
        self.home = tmp_path / "home"
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "BFME_HOME": str(self.paths.base),
            "XDG_DATA_HOME": str(tmp_path / "xdg"),
            "BFME_PROTONPATH": "fake-proton",
            "UMU_LOG": str(tmp_path / "umu.log"),
        }

        for name, value in self.env.items():
            monkeypatch.setenv(name, value)

        monkeypatch.delenv("FLATPAK_ID", raising=False)

        # The downloads come from the local server.
        file_server.files["/setup.exe"] = b"fake-download"
        file_server.files["/tool.exe"] = b"fake-download"
        file_server.files["/api/applications/versionHash?name=online-arena&version=main"] = (
            hashlib.md5(b"arena-binary").hexdigest().encode()
        )
        file_server.files["/application-builds/online-arena-main"] = b"arena-binary"
        monkeypatch.setattr(AioLauncher, "URL", file_server.url("/setup.exe"))
        monkeypatch.setattr(Arena, "FILES_HOST", file_server.url(""))
        monkeypatch.setattr(Arena, "SERVER_HOST", file_server.url(""))
        monkeypatch.setattr(WorkshopStudio, "url", file_server.url("/tool.exe"))
        monkeypatch.setattr(MissionControl, "url", file_server.url("/tool.exe"))

        # The 32-bit extensions are there, the menu folder is shared, and the computer suits Vulkan.
        lib = tmp_path / "lib"
        (lib / "i386-linux-gnu/GL/default").mkdir(parents=True)
        (lib / "i386-linux-gnu/ld-linux.so.2").touch()
        monkeypatch.setattr(SystemCheck, "LIB_ROOT", lib)
        mountinfo = tmp_path / "mountinfo"
        mountinfo.write_text(f"20 1 0:20 / / rw - tmpfs tmpfs rw\n40 20 0:40 / {self.home} rw - ext4 /dev/sda1 rw\n")
        monkeypatch.setattr(MenuShortcuts, "MOUNTINFO", mountinfo)
        monkeypatch.setattr(Graphics, "probe", lambda extra_env=None: ("vulkan", "Vulkan 1.4 on Test GPU"))
        monkeypatch.setattr(AioLauncher, "POLL_SEC", 0.05)
        monkeypatch.setattr(AgeOfTheRing, "WATCH_SEC", 0.05)
        monkeypatch.setattr(Download, "SPEED_INTERVAL_SEC", 0)
        monkeypatch.setattr(engine_jobs, "free_gb", lambda *_args, **_kwargs: 100)

    def make_prefix(self):
        for folder in ("windows", "users/steamuser"):
            (self.paths.drive_c / folder).mkdir(parents=True, exist_ok=True)

    def engine(self, job, *args, cancel=None, **kwargs):
        events = []
        code = job(*args, events.append, cancel, **kwargs)
        return code, events


def lines(events):
    """The events as status lines, without PROGRESS."""
    out = []

    for event in events:
        if isinstance(event, Step):
            out.append(f"@bfme STEP {event.id} {event.status}")
        elif isinstance(event, Check):
            out.append(f"@bfme CHECK {event.id} {event.level} {event.message}")
        elif isinstance(event, Fix):
            out.append(f"@bfme FIX {event.check_id} {event.command}")
        elif isinstance(event, Warn):
            out.append(f"@bfme WARN {event.message}")
        elif isinstance(event, Error):
            out.append(f"@bfme ERROR {event.step or '-'} {event.message}")
        elif isinstance(event, Cancelled):
            out.append("@bfme CANCELLED")
        elif isinstance(event, Done):
            out.append("@bfme DONE")
        elif isinstance(event, SetupStatus):
            out.append(event)

    return out


def without_checks(found):
    """The checks depend on the computer (free disk space); they are tested in test_engine_system_check."""
    out = []

    for line in found:
        if not isinstance(line, str) or not line.startswith(("@bfme CHECK ", "@bfme FIX ")):
            out.append(line)

    return out


def last_status(events):
    found = None

    for event in events:
        if isinstance(event, SetupStatus):
            found = event

    return found


@pytest.fixture
def world(tmp_path, monkeypatch, file_server):
    return World(tmp_path, monkeypatch, file_server)


def status_lines(**changed):
    """The status every job ends with, as a list to splice in: a ready game environment and nothing installed, unless
    changed. Keys use _ for -; programs and games say "installed"."""
    installed = []

    for key, value in changed.items():
        if value == "installed":
            installed.append(key.replace("_", "-"))

    # Age of the Ring's launcher is also where its copies of the games are.
    if "aotr" in installed:
        installed.append("aotr-games")

    complete = changed.get("complete", "no") == "yes"
    report = status(
        *installed,
        prefix_ready=changed.get("prefix", "ready") == "ready",
        complete=complete,
        gpu=changed.get("gpu", "auto"),
        graphics=changed.get("graphics", "vulkan"),
        graphics_cards=0,  # the test's lspci finds no card
        storage_free_gb=100,
    )
    return [report]


NO_WINE_SERVER = "@bfme WARN Could not find the Wine server to close the programs in the game environment. Close any that are still open."


# What is there


def test_status_of_nothing(world):
    code, events = world.engine(jobs.status)

    assert code == jobs.OK
    assert lines(events) == status_lines(prefix="missing")


def test_status_of_a_ready_environment(world):
    world.make_prefix()
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("x")

    code, events = world.engine(jobs.status)

    assert code == jobs.OK
    assert lines(events) == status_lines(aotr="installed", complete="yes")


def test_setup_complete_and_ready_to_open(world):
    assert not jobs.setup_complete()
    world.make_prefix()
    assert not jobs.setup_complete()
    assert not jobs.ready_to_open("aotr")
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("x")
    assert jobs.setup_complete()
    assert jobs.ready_to_open("aotr")
    assert not jobs.ready_to_open("arena")


# Installing


def test_prepare(world):
    code, events = world.engine(jobs.prepare)

    assert code == jobs.OK
    assert without_checks(lines(events)) == [
        "@bfme STEP doctor start",
        "@bfme STEP doctor done",
        "@bfme STEP runner start",
        "@bfme STEP runner done",
        "@bfme STEP prefix start",
        "@bfme STEP prefix done",
        *status_lines(),
        "@bfme DONE",
    ]

    assert last_status(events).prefix_ready
    assert Log("The game environment is ready.") in events


def test_prepare_runs_lspci_only_once(world):
    calls = world.tmp / "lspci.calls"
    executable(
        world.tmp / "bin" / "lspci",
        f"#!/bin/sh\necho call >> '{calls}'\n"
        "printf '%s\\n' "
        "'00:02.0 VGA compatible controller [0300]: Intel Iris Xe [8086:46a6]' "
        "'01:00.0 Display controller [0380]: AMD Radeon RX 6600M [1002:73ff]'\n",
    )

    code, events = world.engine(jobs.prepare)

    assert code == jobs.OK
    assert last_status(events).graphics_cards == 2
    assert calls.read_text().splitlines() == ["call"]


def test_prepare_stops_at_a_failed_check(world, monkeypatch):
    monkeypatch.setattr(doctor.platform, "machine", lambda: "aarch64")
    code, events = world.engine(jobs.prepare)

    assert code == jobs.FAILED
    assert (
        lines(events)[-1]
        == "@bfme ERROR doctor Your system needs a change first. Fix the problems above, then try again."
    )
    assert not world.paths.prefix.exists()


def test_the_aio_launcher_and_the_arena(world):
    world.make_prefix()

    code, events = world.engine(jobs.install, "aio-launcher")

    assert code == jobs.OK
    assert lines(events) == [
        "@bfme STEP aio-launcher start",
        NO_WINE_SERVER,
        "@bfme STEP aio-launcher done",
        "@bfme STEP arena start",
        "@bfme STEP arena done",
        "@bfme STEP shortcuts start",
        "@bfme STEP shortcuts done",
        *status_lines(aio_launcher="installed", arena="installed", complete="yes"),
        "@bfme DONE",
    ]

    assert {"aio-launcher", "arena"} <= last_status(events).programs
    assert (world.home / f".local/share/applications/{MenuShortcuts.RELEASE_APP_ID}.AioLauncher.desktop").is_file()


def test_the_aio_launcher_needs_the_game_environment(world):
    code, events = world.engine(jobs.install, "aio-launcher")

    assert code == jobs.FAILED
    assert lines(events) == ["@bfme ERROR - Set up the game environment first."]


@pytest.mark.parametrize("tool", ["workshop", "mission-control"])
def test_a_tool(world, tool):
    world.make_prefix()

    code, events = world.engine(jobs.install, tool)

    assert code == jobs.OK
    assert lines(events) == [
        f"@bfme STEP {tool} start",
        f"@bfme STEP {tool} done",
        *status_lines(**{tool: "installed"}),
        "@bfme DONE",
    ]


def test_an_unknown_tool(world):
    world.make_prefix()

    code, events = world.engine(jobs.install, "bogus")

    assert code == jobs.FAILED
    assert lines(events) == ["@bfme ERROR - Unknown program: bogus."]


def aotr_zip(world, version="10.0.0"):
    """A small Age of the Ring download, made with 7-Zip as the real one would be read."""
    source = world.tmp / f"zip-source-{version}"
    source.mkdir()
    (source / f"AotR_Standalone_{version}_Installer.exe").write_text("installer")
    (source / f"AotR_Standalone_{version}_Installer-1a.bin").write_bytes(b"x" * 2048)
    zip_path = world.tmp / f"AotR_Standalone_{version}_Installer.zip"
    subprocess.run([SEVENZIP, "a", "-tzip", "-bso0", "-bsp0", str(zip_path), "."], cwd=source, check=True)
    return zip_path


@needs_7zip
def test_age_of_the_rings_steps(world, moddb):
    moddb.publish(aotr_zip(world).read_bytes())
    world.make_prefix()

    code, events = world.engine(jobs.install, "aotr")

    assert code == jobs.OK
    assert lines(events) == [
        "@bfme STEP aotr-download start",
        "@bfme STEP aotr-download done",
        "@bfme STEP aotr-unpack start",
        "@bfme STEP aotr-unpack done",
        "@bfme STEP aotr-install start",
        "@bfme STEP aotr-install done",
        "@bfme STEP aotr-settings start",
        "@bfme STEP aotr-settings done",
        *status_lines(aotr="installed", complete="yes"),
        "@bfme DONE",
    ]


@needs_7zip
def test_age_of_the_ring_downloaded_by_the_app(world, moddb):
    name = moddb.publish(aotr_zip(world).read_bytes())
    world.make_prefix()

    code, events = world.engine(jobs.install, "aotr")

    assert code == jobs.OK
    assert lines(events)[:2] == ["@bfme STEP aotr-download start", "@bfme STEP aotr-download done"]
    assert "aotr" in last_status(events).programs
    assert not (world.paths.downloads / name).exists()  # deleted once unpacked
    assert any(isinstance(event, Speed) for event in events)  # the download reported its speed
    assert Log("Age of the Ring is installed.") in events


@needs_7zip
def test_the_download_can_be_kept(world, moddb):
    name = moddb.publish(aotr_zip(world).read_bytes())
    world.make_prefix()
    world.paths.config.write_text("BFME_KEEP_AOTR_DOWNLOAD=1\n")

    code, _events = world.engine(jobs.install, "aotr")

    assert code == jobs.OK
    assert (world.paths.downloads / name).exists()


def test_when_moddb_cannot_be_read_the_download_fails_with_the_reason(world, moddb):
    moddb.publish(b"x")
    moddb.server.files["/downloads/start/290690"] = b"<html>Please verify you are human</html>"
    world.make_prefix()

    code, events = world.engine(jobs.install, "aotr")

    assert code == jobs.FAILED
    assert events[-1] == Error("aotr-download", "ModDB did not offer a download link. Try again later.")
    assert list(world.paths.downloads.glob("*")) == []


@needs_7zip
def test_a_damaged_download_is_deleted_so_a_retry_downloads_it_again(world, moddb):
    name = moddb.publish(b"PK\x03\x04 not really a zip")
    world.make_prefix()

    code, events = world.engine(jobs.install, "aotr")

    assert code == jobs.FAILED
    assert events[-1].step == "aotr-unpack"
    assert not (world.paths.downloads / name).exists()


def test_without_room_nothing_is_downloaded(world, moddb, monkeypatch):
    moddb.publish(b"x" * 1000)
    world.make_prefix()

    def no_room(self, ctx, remote):
        raise SetupError("Not enough free space.")

    monkeypatch.setattr(AgeOfTheRing, "check_space", no_room)
    code, events = world.engine(jobs.install, "aotr")

    assert code == jobs.FAILED
    assert events[-1] == Error("aotr-download", "Not enough free space.")
    assert list(world.paths.downloads.glob("*")) == []


@needs_7zip
def test_a_retry_after_a_failed_install_does_not_download_again(world, moddb, monkeypatch):
    moddb.publish(aotr_zip(world).read_bytes())
    world.make_prefix()
    monkeypatch.setenv("NO_INSTALL", "1")
    executable(
        world.tmp / "bin" / "umu-run",
        FAKE_UMU.replace(
            "  *AotR_Standalone*Installer.exe)\n",
            '  *AotR_Standalone*Installer.exe)\n      [ -n "$NO_INSTALL" ] && exit 3\n',
        ),
    )

    code, _events = world.engine(jobs.install, "aotr")
    assert code == jobs.FAILED
    downloads_before = len(moddb.server.requests)

    monkeypatch.delenv("NO_INSTALL")
    code, events = world.engine(jobs.install, "aotr")

    assert code == jobs.OK
    assert Step("aotr-unpack", "skip") in events
    mirror_requests = [path for path, _range in moddb.server.requests[downloads_before:] if "/mirror/" in path]
    assert mirror_requests == []


@needs_7zip
def test_age_of_the_ring_from_local_zip_skips_moddb_and_keeps_the_players_file(world, monkeypatch):
    from bfme_wizard.engine.programs.aotr import ModDB

    monkeypatch.setattr(ModDB, "PAGE_URL", "http://127.0.0.1:1/unreachable")
    local_zip = world.tmp / "my-aotr-download.zip"
    aotr_zip(world).replace(local_zip)
    world.make_prefix()

    code, events = world.engine(jobs.install, "aotr", aotr_zip=local_zip)

    assert code == jobs.OK
    assert lines(events) == [
        "@bfme STEP aotr-download skip",
        "@bfme STEP aotr-unpack start",
        "@bfme STEP aotr-unpack done",
        "@bfme STEP aotr-install start",
        "@bfme STEP aotr-install done",
        "@bfme STEP aotr-settings start",
        "@bfme STEP aotr-settings done",
        *status_lines(aotr="installed", complete="yes"),
        "@bfme DONE",
    ]
    assert local_zip.is_file()  # never deletes the player's own zip
    assert Log(f"Using {local_zip.name}.") in events


@needs_7zip
def test_a_bad_local_zip_fails_in_unpack_without_deleting_the_players_file(world):
    bad_zip = world.tmp / "broken.zip"
    bad_zip.write_bytes(b"PK\x03\x04 not really a zip")
    world.make_prefix()

    code, events = world.engine(jobs.install, "aotr", aotr_zip=bad_zip)

    assert code == jobs.FAILED
    assert events[-1].step == "aotr-unpack"
    assert "Choose another file" in events[-1].message
    assert bad_zip.is_file()  # never deletes the player's own zip


@needs_7zip
def test_a_retry_after_a_failed_install_from_local_zip_skips_unpacking_again(world, monkeypatch):
    local_zip = aotr_zip(world)
    world.make_prefix()
    monkeypatch.setenv("NO_INSTALL", "1")
    executable(
        world.tmp / "bin" / "umu-run",
        FAKE_UMU.replace(
            "  *AotR_Standalone*Installer.exe)\n",
            '  *AotR_Standalone*Installer.exe)\n      [ -n "$NO_INSTALL" ] && exit 3\n',
        ),
    )

    code, _events = world.engine(jobs.install, "aotr", aotr_zip=local_zip)
    assert code == jobs.FAILED

    monkeypatch.delenv("NO_INSTALL")
    code, events = world.engine(jobs.install, "aotr", aotr_zip=local_zip)

    assert code == jobs.OK
    assert Step("aotr-download", "skip") in events
    assert Step("aotr-unpack", "skip") in events
    assert local_zip.is_file()


# Changing what is there


@pytest.mark.parametrize("key", ["aio-launcher", "arena", "aotr", "workshop", "mission-control"])
def test_remove(world, key):
    world.make_prefix()

    for exe in (
        AIO_LAUNCHER.exe(world.paths),
        ARENA.exe(world.paths),
        AOTR.exe(world.paths),
        program("workshop").exe(world.paths),
        program("mission-control").exe(world.paths),
    ):
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("x")

    code, events = world.engine(jobs.remove, key)

    everything_but_this = {
        "aio_launcher": "installed",
        "arena": "installed",
        "aotr": "installed",
        "workshop": "installed",
        "mission_control": "installed",
        "complete": "yes",
    }
    everything_but_this[key.replace("-", "_")] = "missing"

    assert code == jobs.OK
    assert lines(events) == [
        NO_WINE_SERVER,
        *status_lines(**everything_but_this),
        "@bfme DONE",
    ]


@pytest.mark.parametrize("backend", ["vulkan", "opengl"])
def test_switching_graphics(world, backend):
    world.make_prefix()

    code, events = world.engine(jobs.switch_graphics, backend)

    assert code == jobs.OK
    assert lines(events) == [*status_lines(graphics=backend), "@bfme DONE"]


def test_reset(world):
    world.make_prefix()
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("x")

    code, events = world.engine(jobs.reset)

    assert code == jobs.OK
    assert lines(events) == [NO_WINE_SERVER]

    assert not world.paths.prefix.exists()


def test_repair_verifies_proton_repairs_prefix_and_syncs_shortcuts_without_deleting_games(world, monkeypatch):
    world.make_prefix()
    # Installed games, Age of the Ring (blocked by a stale marker), and user Options.ini.
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("aotr-keep")
    (world.paths.prefix / AOTR.INSTALLING).touch()
    (world.paths.prefix / AIO_LAUNCHER.INSTALLING).touch()
    options = world.paths.roaming / "My Battle for Middle-earth II Files/Options.ini"
    options.parent.mkdir(parents=True)
    options.write_text("Resolution = 1920 1080\n")
    extracting = world.paths.base / "proton/.extracting"
    extracting.mkdir(parents=True)
    cache = world.paths.base / "dxvk-cache"
    cache.mkdir(parents=True)
    (cache / "broken.dxvk-cache").write_bytes(b"bad")
    dll = OverlayPattern(world.paths).dll
    dll.parent.mkdir(parents=True, exist_ok=True)
    dll.write_bytes(fake_dxvk())

    ensured = []

    def fake_ensure(self, on_progress, cancel, emit):
        ensured.append(self.folder)
        return "fake-proton"

    monkeypatch.setattr(Proton, "ensure", fake_ensure)

    code, events = world.engine(jobs.repair)

    assert code == jobs.OK
    assert len(ensured) == 1
    assert not (world.paths.prefix / AOTR.INSTALLING).exists()
    assert not (world.paths.prefix / AIO_LAUNCHER.INSTALLING).exists()
    assert not extracting.exists()
    assert not cache.exists()
    assert AOTR.exe(world.paths).read_text() == "aotr-keep"
    assert options.read_text() == "Resolution = 1920 1080\n"
    assert overlay_hooks(load(dll.read_bytes(), IMAGE_BASE), IMAGE_BASE) is not None
    assert (world.home / f".local/share/applications/{MenuShortcuts.RELEASE_APP_ID}.Aotr.desktop").is_file()
    assert lines(events) == [
        NO_WINE_SERVER,
        *status_lines(aotr="installed", complete="yes"),
        "@bfme DONE",
    ]
    assert Log("The game environment was repaired.") in events


def test_repair_fails_when_another_setup_holds_the_lock(world):
    world.make_prefix()

    with SetupLock(world.paths):
        code, events = world.engine(jobs.repair)

    assert code == jobs.FAILED
    assert events[-1] == Error(None, "Another setup is already running. Wait for it to finish.")


# What only the engine does


def test_a_stop_takes_effect_before_the_next_step(world):
    cancel = threading.Event()
    cancel.set()

    code, events = world.engine(jobs.prepare, cancel=cancel)

    assert code == jobs.STOPPED
    assert lines(events) == ["@bfme CANCELLED"]


def test_another_setup_holding_the_lock_is_an_error(world):
    world.make_prefix()

    with SetupLock(world.paths):
        code, events = world.engine(jobs.install, "workshop")

    assert code == jobs.FAILED
    assert events[-1] == Error(None, "Another setup is already running. Wait for it to finish.")


def test_missing_32bit_extensions_stop_before_proton_runs(world, monkeypatch):
    monkeypatch.setattr(SystemCheck, "LIB_ROOT", world.tmp / "nothing")
    world.make_prefix()

    code, events = world.engine(jobs.install, "aio-launcher")

    assert code == jobs.FAILED
    assert events[-1] == Error("aio-launcher", "The 32-bit Flatpak extensions are not installed.")
    assert not Path(world.env["UMU_LOG"]).exists()


def test_a_bad_config_file_is_an_error(world):
    world.paths.base.mkdir(parents=True)
    world.paths.config.write_text("BFME_GRAPHICS=direct3d\n")

    code, events = world.engine(jobs.status)

    assert code == jobs.FAILED
    assert events == [Error(None, 'BFME_GRAPHICS must be vulkan or opengl, not "direct3d".')]


def test_progress_is_reported_while_proton_downloads(world, monkeypatch, file_server):
    seen = []

    def ensure(self, on_progress, cancel, emit):
        on_progress(50)
        on_progress(100)
        return "fake-proton"

    monkeypatch.setattr(Proton, "ensure", ensure)

    code, events = world.engine(jobs.prepare)

    for event in events:
        if isinstance(event, Progress):
            seen.append(event.percent)

    assert code == jobs.OK
    assert seen == [50, 100]


# Opening a program


def test_opening_age_of_the_ring_starts_it_from_its_folder(world):
    world.make_prefix()
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("x")

    code, events = world.engine(jobs.open_program, "aotr")

    assert code == jobs.OK
    assert Path(world.env["UMU_LOG"]).read_text().splitlines()[-1] == f"umu {AOTR.exe(world.paths)}"
    assert events[-1].text.startswith("Starting Age of the Ring. Log: ")


def test_opening_a_missing_program_says_so(world):
    world.make_prefix()

    code, events = world.engine(jobs.open_program, "workshop")

    assert code == jobs.FAILED
    assert events[-1] == Error(None, "Workshop Studio is not installed.")


def test_opening_the_aio_launcher_installs_it_first(world):
    world.make_prefix()

    code, events = world.engine(jobs.open_program, "aio-launcher")

    assert code == jobs.OK
    assert AIO_LAUNCHER.installed(world.paths)
    assert events[-1].text.startswith("Starting the AIO Launcher. Log: ")
    assert list(world.paths.logs.glob("aio-launcher-2*.log"))


@pytest.mark.parametrize("key", ["arena", "aio-launcher"])
def test_opening_any_program_gives_dxvk_what_the_arenas_overlay_looks_for(world, key):
    # Also the AIO Launcher: its Multiplayer tab starts the Arena without BFME Installer.
    world.make_prefix()
    dll = OverlayPattern(world.paths).dll
    dll.parent.mkdir(parents=True)
    dll.write_bytes(fake_dxvk())

    code, events = world.engine(jobs.open_program, key)

    assert code == jobs.OK
    assert program(key).installed(world.paths)
    assert overlay_hooks(load(dll.read_bytes(), IMAGE_BASE), IMAGE_BASE) is not None
    assert Log(f"Added what the Arena's in-game overlay looks for to {dll}.") in events
    assert [event for event in events if isinstance(event, Warn) and "overlay" in event.message] == []


def test_opening_the_arena_with_opengl_gives_wines_d3d9_what_its_overlay_looks_for(world):
    proton = world.tmp / "proton/files/lib/wine"

    for name, data in (("i386-windows/d3d9.dll", fake_wine_d3d9()), ("x86_64-windows/d3d9.dll", b"Wine, 64-bit")):
        (proton / name).parent.mkdir(parents=True, exist_ok=True)
        (proton / name).write_bytes(data)

    world.make_prefix()
    world.paths.config.write_text(f"BFME_GRAPHICS=opengl\nBFME_PROTONPATH={world.tmp / 'proton'}\n")

    code, events = world.engine(jobs.open_program, "arena")

    dll = OverlayPattern(world.paths).dll
    assert code == jobs.OK
    assert dll.read_bytes() == OverlayPattern.with_pattern(fake_wine_d3d9())
    assert overlay_hooks(load(dll.read_bytes(), IMAGE_BASE), IMAGE_BASE) is not None
    assert [event for event in events if isinstance(event, Warn) and "overlay" in event.message] == []


def test_the_lock_is_free_while_the_program_runs(world, monkeypatch):
    world.make_prefix()
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("x")
    held = []

    def open_aotr(*args):
        with SetupLock(world.paths):
            held.append(True)

        return 0

    monkeypatch.setattr(AgeOfTheRing, "open", open_aotr)
    world.engine(jobs.open_program, "aotr")

    assert held == [True]


def test_opening_a_program_returns_its_exit_code(world):
    world.make_prefix()
    AOTR.exe(world.paths).parent.mkdir(parents=True)
    AOTR.exe(world.paths).write_text("x")
    executable(world.tmp / "bin" / "umu-run", "#!/bin/sh\nexit 42\n")

    code, events = world.engine(jobs.open_program, "aotr")

    assert code == 42
    assert events[-1].text.startswith("Starting Age of the Ring. Log: ")


# Opening a game directly


def test_opening_an_installed_game_starts_it_from_its_folder_and_logs(world):
    world.make_prefix()
    bfme2 = game("bfme2")
    folder = bfme2.game_dir(world.paths)
    folder.mkdir(parents=True)
    (folder / bfme2.exe).write_text("x")
    cwd_file = world.tmp / "game.cwd"
    executable(
        world.tmp / "bin" / "umu-run",
        f'#!/bin/sh\npwd > "{cwd_file}"\necho "umu $*" >> "$UMU_LOG"\nexit 0\n',
    )

    code, events = world.engine(jobs.open_game, "bfme2")

    assert code == jobs.OK
    assert Path(world.env["UMU_LOG"]).read_text().splitlines()[-1] == f"umu {folder / bfme2.exe}"
    assert cwd_file.read_text().strip() == str(folder)
    assert events[-1].text.startswith("Starting BFME 2. Log: ")
    assert list(world.paths.logs.glob("bfme2-2*.log"))


def test_opening_a_missing_game_says_so(world):
    world.make_prefix()

    code, events = world.engine(jobs.open_game, "bfme2")

    assert code == jobs.FAILED
    assert events[-1] == Error(None, "BFME 2 is not installed.")


def test_opening_age_of_the_ring_directly_is_refused(world):
    world.make_prefix()
    aotr_game = game("aotr-games")
    aotr_game.game_dir(world.paths).mkdir(parents=True)
    (aotr_game.game_dir(world.paths) / aotr_game.exe).write_text("x")

    code, events = world.engine(jobs.open_game, "aotr-games")

    assert code == jobs.FAILED
    assert events[-1] == Error(None, "Age of the Ring must be started from its own launcher.")


def test_opening_an_unknown_game_fails(world):
    world.make_prefix()

    code, events = world.engine(jobs.open_game, "bogus")

    assert code == jobs.FAILED
    assert events[-1] == Error(None, "Unknown game: bogus.")


def test_opening_a_game_returns_its_exit_code(world):
    world.make_prefix()
    rotwk = game("rotwk")
    rotwk.game_dir(world.paths).mkdir(parents=True)
    (rotwk.game_dir(world.paths) / rotwk.exe).write_text("x")
    executable(world.tmp / "bin" / "umu-run", "#!/bin/sh\nexit 42\n")

    code, events = world.engine(jobs.open_game, "rotwk")

    assert code == 42
    assert events[-1].text.startswith("Starting Rise of the Witch-king. Log: ")


def test_the_lock_is_free_while_a_game_runs(world, monkeypatch):
    world.make_prefix()
    bfme1 = game("bfme1")
    bfme1.game_dir(world.paths).mkdir(parents=True)
    (bfme1.game_dir(world.paths) / bfme1.exe).write_text("x")
    held = []

    def open_game_stub(*args):
        with SetupLock(world.paths):
            held.append(True)

        return 0

    monkeypatch.setattr(Game, "open", open_game_stub)
    code, _events = world.engine(jobs.open_game, "bfme1")

    assert code == jobs.OK
    assert held == [True]


def test_changing_a_setting_reports_where_things_stand(world):
    world.make_prefix()

    code, events = world.engine(jobs.change_option, "gpu", "integrated")

    assert code == jobs.OK
    assert lines(events) == [*status_lines(gpu="integrated"), "@bfme DONE"]


# Custom storage location


def test_set_storage_saves_folder_adopts_existing_prefix_and_resets_to_default(world, monkeypatch):
    from bfme_wizard.engine import storage

    mountinfo = world.tmp / "storage-mountinfo"
    mountinfo.write_text("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n")
    monkeypatch.setattr(storage, "MOUNTINFO", mountinfo)

    ext = world.tmp / "external-ssd"
    ext.mkdir()
    ext_paths = Paths(world.paths.base, ext)
    for folder in ("windows", "users/steamuser"):
        (ext_paths.drive_c / folder).mkdir(parents=True, exist_ok=True)
    AOTR.exe(ext_paths).parent.mkdir(parents=True, exist_ok=True)
    AOTR.exe(ext_paths).write_text("x")

    code, events = world.engine(jobs.set_storage, ext)

    assert code == jobs.OK
    assert (ext / storage.STORAGE_MARKER).is_file()
    found = [e for e in events if isinstance(e, SetupStatus)][-1]
    assert found.storage_path == str(ext)
    assert found.storage_available is True
    assert found.prefix_ready is True
    assert "aotr" in found.programs
    assert jobs.ready_to_open("aotr") is True

    # Reset back to default (None), or by choosing base itself.
    code, events = world.engine(jobs.set_storage, None)
    assert code == jobs.OK
    found = [e for e in events if isinstance(e, SetupStatus)][-1]
    assert found.storage_path == ""
    assert found.storage_available is True
    assert found.prefix_ready is False


def test_set_storage_reset_overrides_environment_variable(world, monkeypatch):
    from bfme_wizard.engine import storage

    mountinfo = world.tmp / "storage-mountinfo"
    mountinfo.write_text("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n")
    monkeypatch.setattr(storage, "MOUNTINFO", mountinfo)

    ext = world.tmp / "env-drive"
    ext.mkdir()
    monkeypatch.setenv("BFME_STORAGE_DIR", str(ext))

    code, events = world.engine(jobs.set_storage, None)

    assert code == jobs.OK
    found = [e for e in events if isinstance(e, SetupStatus)][-1]
    assert found.storage_path == ""
    assert Paths.of().has_custom_storage is False


def test_set_storage_rejects_invalid_and_nested_folders_without_changing_config(world, monkeypatch):
    from bfme_wizard.engine import storage

    mountinfo = world.tmp / "storage-mountinfo"
    mountinfo.write_text("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n")
    monkeypatch.setattr(storage, "MOUNTINFO", mountinfo)
    monkeypatch.setattr(storage, "portal_host_path", lambda _p: "/data/bfme")

    # Portal path emits a Fix.
    code, events = world.engine(jobs.set_storage, Path("/run/user/1000/doc/abc123/bfme"))
    assert code == jobs.FAILED
    assert any(isinstance(e, Fix) and e.check_id == "storage" and "/data/bfme" in e.command for e in events)
    assert any(isinstance(e, Error) for e in events)
    assert not world.paths.config.exists()

    # Subfolder of base (e.g. base/logs) is rejected.
    inside_base = world.paths.base / "logs"
    inside_base.mkdir(parents=True)
    code, _ = world.engine(jobs.set_storage, inside_base)
    assert code == jobs.FAILED

    # Picking a prefix folder itself is rejected.
    ext_prefix = world.tmp / "other/prefix"
    (ext_prefix / "drive_c").mkdir(parents=True)
    code, _ = world.engine(jobs.set_storage, ext_prefix)
    assert code == jobs.FAILED
    assert not world.paths.config.exists()


def test_disconnected_and_empty_mount_point_keep_shortcuts_and_block_jobs(world, monkeypatch):
    from bfme_wizard.engine import storage

    mountinfo = world.tmp / "storage-mountinfo"
    mountinfo.write_text("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n")
    monkeypatch.setattr(storage, "MOUNTINFO", mountinfo)

    ext = world.tmp / "mnt-ssd"
    ext.mkdir()
    assert world.engine(jobs.set_storage, ext)[0] == jobs.OK

    # Pretend a shortcut already exists on the host menu.
    shortcut = Paths.menu_dir(world.env) / "com.jgbmichalski.BfmeInstaller.Aotr.desktop"
    shortcut.parent.mkdir(parents=True, exist_ok=True)
    shortcut.write_text("[Desktop Entry]\nName=Age of the Ring\n")

    # Simulate an unmounted fstab mount point: the empty directory stays, but the marker disappears.
    (ext / storage.STORAGE_MARKER).unlink()

    code, events = world.engine(jobs.status)
    assert code == jobs.OK
    found = [e for e in events if isinstance(e, SetupStatus)][-1]
    assert found.storage_available is False
    assert found.storage_path == str(ext)
    assert found.storage_free_gb is None
    assert found.complete is False
    assert jobs.ready_to_open("aotr") is False

    # Syncing shortcuts must not remove existing shortcuts while disconnected.
    sync_code, _ = world.engine(jobs.sync_shortcuts)
    assert sync_code == jobs.OK
    assert shortcut.is_file()

    # Every mutating/open job fails cleanly without writing anything into the empty mount point.
    for call in (
        (jobs.install, "aio-launcher"),
        (jobs.remove, "aotr"),
        (jobs.repair,),
        (jobs.reset,),
        (jobs.stop_session,),
        (jobs.open_program, "aotr"),
        (jobs.open_game, "bfme2"),
    ):
        assert world.engine(*call)[0] == jobs.FAILED

    assert list(ext.iterdir()) == []


# Stopping running programs


def test_stop_session_ends_wine_session_and_does_not_block_on_setup_lock(world, monkeypatch):
    world.make_prefix()
    proton_folder = world.tmp / "proton"
    wineserver_log = world.tmp / "wineserver.log"
    executable(proton_folder / "files/bin/wineserver", f"#!/bin/sh\necho \"$WINEPREFIX $*\" >> '{wineserver_log}'\n")
    monkeypatch.setenv("BFME_PROTONPATH", str(proton_folder))

    with SetupLock(world.paths):
        code, events = world.engine(jobs.stop_session)

    assert code == jobs.OK
    assert wineserver_log.read_text() == f"{world.paths.prefix} -k\n{world.paths.prefix} -w\n"
    assert Log("Stopped all running programs.") in events
    assert lines(events) == ["@bfme DONE"]


def test_stop_session_without_wineserver_warns_and_fails(world):
    from bfme_wizard.engine.proton import NO_WINE_SERVER as NO_WINE_SERVER_MSG

    world.make_prefix()

    code, events = world.engine(jobs.stop_session)

    assert code == jobs.FAILED
    assert lines(events) == [NO_WINE_SERVER, f"@bfme ERROR - {NO_WINE_SERVER_MSG}"]


def test_status_computes_storage_free_gb_for_default_and_custom_storage(tmp_path, monkeypatch):
    from collections import namedtuple

    from bfme_wizard.engine import storage

    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda _p: Usage(0, 0, 77 * 1024**3))
    executable(tmp_path / "bin" / "lspci", "#!/bin/sh\n")
    env = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "BFME_HOME": str(tmp_path / "data")}

    events = []
    assert Engine(env).status(events.append) == Engine.OK
    found = last_status(events)
    assert found.storage_free_gb == 77

    ext = tmp_path / "ext"
    ext.mkdir()
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda _p: Usage(0, 0, 250 * 1024**3))
    events_custom = []
    assert Engine({**env, "BFME_STORAGE_DIR": str(ext)}).status(events_custom.append) == Engine.OK
    assert last_status(events_custom).storage_free_gb == 250

    missing = tmp_path / "unplugged"
    events_missing = []
    assert Engine({**env, "BFME_STORAGE_DIR": str(missing)}).status(events_missing.append) == Engine.OK
    assert last_status(events_missing).storage_free_gb is None
