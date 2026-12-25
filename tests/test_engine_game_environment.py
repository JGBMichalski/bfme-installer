"""engine.game_environment: the game environment, its settings and the graphics backend."""

import stat
import threading
import time
from pathlib import Path

import pytest

from bfme_wizard.engine.config import Config, ConfigFile
from bfme_wizard.engine.errors import JobCancelled, SetupError
from bfme_wizard.engine.events import Log, Warn
from bfme_wizard.engine.game_environment import GameEnvironment
from bfme_wizard.engine.graphics import Graphics
from bfme_wizard.engine.overlay_pattern import CONSEQUENCE, OverlayPattern
from bfme_wizard.engine.paths import Paths
from tests.fake_dll import IMAGE_BASE, fake_dxvk, fake_wine_d3d9, load, overlay_hooks
from tests.helpers import context

# Logs each call's arguments. Called with "" (the first start) it makes the prefix as umu would. `reg import` keeps a copy of
# the file in REG_COPY, and fails with IMPORT_FAIL. REG_FAIL makes `reg add`
# fail for that value name.
FAKE_UMU = r"""#!/bin/sh
printf '%s\n' "$*" >> "$UMU_LOG"
if [ "$1" = "" ]; then
  [ -n "$UMU_BROKEN" ] && { echo "umu: something broke"; exit 1; }
  mkdir -p "$WINEPREFIX/drive_c/windows" "$WINEPREFIX/drive_c/users/steamuser"
  exit 1
fi
if [ "$1" = "reg" ] && [ "$2" = "import" ]; then
  cp "$WINEPREFIX/drive_c/bfme-settings.reg" "$REG_COPY"
  [ -n "$IMPORT_FAIL" ] && exit 1
  exit 0
fi
[ -n "$REG_FAIL" ] && [ "$5" = "$REG_FAIL" ] && exit 1
exit 0
"""


def executable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """The environment for the engine: the fake umu-run first on PATH, its log, and the data folder."""
    executable(tmp_path / "bin" / "umu-run", FAKE_UMU)
    executable(tmp_path / "bin" / "lspci", "#!/bin/sh\n")
    values = {
        "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "BFME_HOME": str(tmp_path / "data"),
        "BFME_PROTONPATH": "fake-proton",
        "UMU_LOG": str(tmp_path / "umu.log"),
        "REG_COPY": str(tmp_path / "imported.reg"),
    }

    for name, value in values.items():
        monkeypatch.setenv(name, value)

    return values


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


def make_prefix(paths):
    for folder in ("windows", "users/steamuser"):
        (paths.drive_c / folder).mkdir(parents=True, exist_ok=True)


def umu_calls(env):
    log = Path(env["UMU_LOG"])
    calls = log.read_text().splitlines() if log.exists() else []
    log.unlink(missing_ok=True)
    return calls


def logs(events):
    out = []

    for event in events:
        if isinstance(event, Log):
            out.append(event.text)

    return out


# Ready or not


def test_ready_needs_both_folders_and_no_creation_marker(paths):
    assert not GameEnvironment(paths).ready()
    (paths.drive_c / "windows").mkdir(parents=True)
    assert not GameEnvironment(paths).ready()
    (paths.drive_c / "users/steamuser").mkdir(parents=True)
    assert GameEnvironment(paths).ready()
    (paths.prefix / ".bfme-creating").touch()
    assert not GameEnvironment(paths).ready()


# Creating it


def test_creating_runs_umu_once_without_runinprefix_and_leaves_no_marker(env, paths):
    events = []

    GameEnvironment(paths).create(context(paths, events.append, config=Config()))

    assert GameEnvironment(paths).ready()
    assert umu_calls(env) == [""]
    assert (paths.logs / "prefix-create.log").exists()
    assert logs(events) == ["Creating the Proton prefix. The first start downloads Proton and takes a few minutes."]


def test_a_failed_creation_says_where_to_look_and_stays_unfinished(env, paths, monkeypatch):
    monkeypatch.setenv("UMU_BROKEN", "1")
    events = []

    with pytest.raises(SetupError, match="Could not create the prefix. See .*prefix-create.log"):
        GameEnvironment(paths).create(context(paths, events.append, config=Config()))

    assert (paths.prefix / ".bfme-creating").exists()
    assert logs(events)[-1] == "umu: something broke"


def test_cancelling_prefix_creation_stops_umu_and_leaves_creating_marker(tmp_path, env, paths):
    executable(tmp_path / "bin" / "umu-run", "#!/bin/sh\nexec /bin/sleep 30\n")
    cancel = threading.Event()
    threading.Timer(0.15, cancel.set).start()
    started = time.monotonic()

    with pytest.raises(JobCancelled):
        GameEnvironment(paths).create(context(paths, [].append, cancel=cancel, config=Config()))

    assert time.monotonic() - started < 3.0
    assert (paths.prefix / GameEnvironment.CREATING_MARKER).exists()
    assert not GameEnvironment(paths).ready()


# The settings

DLL_OVERRIDES = "HKCU\\Software\\Wine\\DllOverrides"
SETTINGS_ALWAYS = [
    f"reg add {DLL_OVERRIDES} /v mfc71 /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v msvcp71 /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v msvcr71 /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v dinput8 /t REG_SZ /d native,builtin /f",
    "reg add HKCU\\Software\\Microsoft\\Avalon.Graphics /v DisableHWAcceleration /t REG_DWORD /d 1 /f",
]
SETTINGS_VULKAN = SETTINGS_ALWAYS + [
    f"reg add {DLL_OVERRIDES} /v d3d8 /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v d3d9 /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v d3d10core /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v d3d11 /t REG_SZ /d native,builtin /f",
    f"reg add {DLL_OVERRIDES} /v dxgi /t REG_SZ /d native,builtin /f",
]
SETTINGS_OPENGL = SETTINGS_ALWAYS + [
    f"reg add {DLL_OVERRIDES} /v d3d8 /t REG_SZ /d builtin /f",
    f"reg add {DLL_OVERRIDES} /v d3d9 /t REG_SZ /d builtin /f",
    f"reg add {DLL_OVERRIDES} /v d3d10core /t REG_SZ /d builtin /f",
    f"reg add {DLL_OVERRIDES} /v d3d11 /t REG_SZ /d builtin /f",
    f"reg add {DLL_OVERRIDES} /v dxgi /t REG_SZ /d builtin /f",
]
# One by one, when the import fails.
SETTINGS = {"vulkan": SETTINGS_VULKAN, "opengl": SETTINGS_OPENGL}
IMPORT = "reg import C:\\bfme-settings.reg"

REG_FILE_START = (
    "REGEDIT4\r\n"
    "\r\n"
    "[HKEY_CURRENT_USER\\Software\\Wine\\DllOverrides]\r\n"
    '"mfc71"="native,builtin"\r\n'
    '"msvcp71"="native,builtin"\r\n'
    '"msvcr71"="native,builtin"\r\n'
    '"dinput8"="native,builtin"\r\n'
    "\r\n"
    "[HKEY_CURRENT_USER\\Software\\Microsoft\\Avalon.Graphics]\r\n"
    '"DisableHWAcceleration"=dword:00000001\r\n'
    "\r\n"
    "[HKEY_CURRENT_USER\\Software\\Wine\\DllOverrides]\r\n"
)
REG_FILE = {
    "vulkan": REG_FILE_START + '"d3d8"="native,builtin"\r\n"d3d9"="native,builtin"\r\n"d3d10core"="native,builtin"\r\n'
    '"d3d11"="native,builtin"\r\n"dxgi"="native,builtin"\r\n',
    "opengl": REG_FILE_START + '"d3d8"="builtin"\r\n"d3d9"="builtin"\r\n"d3d10core"="builtin"\r\n"d3d11"="builtin"\r\n'
    '"dxgi"="builtin"\r\n',
}


@pytest.mark.parametrize("backend", ["vulkan", "opengl"])
def test_the_settings_for_each_backend_are_imported_at_once(env, paths, backend):
    make_prefix(paths)

    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config(graphics=backend)), force=True)

    assert umu_calls(env) == [IMPORT]
    assert Path(env["REG_COPY"]).read_bytes().decode("ascii") == REG_FILE[backend]
    assert not (paths.drive_c / "bfme-settings.reg").exists()
    assert sorted(p.name for p in paths.prefix.glob(".bfme-settings-v*")) == [".bfme-settings-v4"]


def test_the_settings_are_applied_once_per_version(env, paths):
    make_prefix(paths)
    (paths.prefix / ".bfme-settings-v3").touch()

    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config()))
    assert umu_calls(env) == [IMPORT]
    assert [p.name for p in paths.prefix.glob(".bfme-settings-v*")] == [
        f".bfme-settings-v{GameEnvironment.SETTINGS_VERSION}"
    ]

    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config()))
    assert umu_calls(env) == []

    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config()), force=True)
    assert umu_calls(env) == [IMPORT]


def test_settings_reapply_when_adopted_prefix_uses_a_different_graphics_backend(env, paths):
    make_prefix(paths)

    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config(graphics="opengl")))
    assert umu_calls(env) == [IMPORT]

    # Same backend skips re-import.
    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config(graphics="opengl")))
    assert umu_calls(env) == []

    # Switching config to Vulkan (or adopting an OpenGL prefix under Vulkan) re-applies registry overrides.
    GameEnvironment(paths).apply_settings(context(paths, [].append, config=Config(graphics="vulkan")))
    assert umu_calls(env) == [IMPORT]
    assert Path(env["REG_COPY"]).read_bytes().decode("ascii") == REG_FILE["vulkan"]


@pytest.mark.parametrize("backend", ["vulkan", "opengl"])
def test_when_the_import_fails_they_are_set_one_by_one(env, paths, monkeypatch, backend):
    make_prefix(paths)
    monkeypatch.setenv("IMPORT_FAIL", "1")
    events = []

    GameEnvironment(paths).apply_settings(context(paths, events.append, config=Config(graphics=backend)))

    assert umu_calls(env) == [IMPORT, *SETTINGS[backend]]
    assert [e for e in events if isinstance(e, Warn)] == []
    assert not (paths.drive_c / "bfme-settings.reg").exists()


def test_a_setting_that_fails_one_by_one_is_a_warning(env, paths, monkeypatch):
    make_prefix(paths)
    monkeypatch.setenv("IMPORT_FAIL", "1")
    monkeypatch.setenv("REG_FAIL", "DisableHWAcceleration")
    events = []

    GameEnvironment(paths).apply_settings(context(paths, events.append, config=Config()))

    warnings = [e for e in events if isinstance(e, Warn)]
    assert warnings == [Warn(f"Could not set DisableHWAcceleration. See {paths.logs / 'prefix-settings.log'}")]
    assert (paths.prefix / f".bfme-settings-v{GameEnvironment.SETTINGS_VERSION}").exists()


def test_cancelling_apply_settings_stops_import_cleans_reg_file_and_skips_marker(tmp_path, env, paths):
    make_prefix(paths)
    executable(tmp_path / "bin" / "umu-run", "#!/bin/sh\nexec /bin/sleep 30\n")
    cancel = threading.Event()
    threading.Timer(0.15, cancel.set).start()
    started = time.monotonic()

    with pytest.raises(JobCancelled):
        GameEnvironment(paths).apply_settings(context(paths, [].append, cancel=cancel, config=Config()))

    assert time.monotonic() - started < 3.0
    assert not (paths.drive_c / GameEnvironment.SETTINGS_FILE).exists()
    assert not (paths.prefix / f".bfme-settings-v{GameEnvironment.SETTINGS_VERSION}").exists()


def test_cancelling_apply_settings_fallback_stops_remaining_reg_adds(tmp_path, env, paths, monkeypatch):
    make_prefix(paths)
    monkeypatch.setenv("IMPORT_FAIL", "1")
    executable(
        tmp_path / "bin" / "umu-run",
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$UMU_LOG"\nif [ "$1" = reg ] && [ "$2" = import ]; then exit 1; fi\nexec /bin/sleep 30\n',
    )
    cancel = threading.Event()
    threading.Timer(0.15, cancel.set).start()

    with pytest.raises(JobCancelled):
        GameEnvironment(paths).apply_settings(context(paths, [].append, cancel=cancel, config=Config()))

    assert len(umu_calls(env)) == 2  # reg import + only the first reg add before cancellation
    assert not (paths.drive_c / GameEnvironment.SETTINGS_FILE).exists()
    assert not (paths.prefix / f".bfme-settings-v{GameEnvironment.SETTINGS_VERSION}").exists()


def test_prepare_creates_a_missing_prefix_then_applies_the_settings(env, paths):
    GameEnvironment(paths).prepare(context(paths, [].append, config=Config()))

    assert umu_calls(env) == ["", IMPORT]

    GameEnvironment(paths).prepare(context(paths, [].append, config=Config()))
    assert umu_calls(env) == []


def test_prepare_gives_dxvk_what_the_arenas_overlay_looks_for(env, paths):
    make_prefix(paths)
    dll = OverlayPattern(paths).dll
    dll.parent.mkdir(parents=True)
    dll.write_bytes(fake_dxvk())

    GameEnvironment(paths).prepare(context(paths, [].append, config=Config()))

    assert overlay_hooks(load(dll.read_bytes(), IMAGE_BASE), IMAGE_BASE) is not None


# The graphics' own d3d9.dll, from Proton

# What a Proton has, in the folders Proton 8 and later use. The 64-bit ones are copied as they are.
PROTON_D3D9 = {
    "lib/wine/dxvk/i386-windows/d3d9.dll": fake_dxvk(),
    "lib/wine/dxvk/x86_64-windows/d3d9.dll": b"DXVK, 64-bit",
    "lib/wine/i386-windows/d3d9.dll": fake_wine_d3d9(),
    "lib/wine/x86_64-windows/d3d9.dll": b"Wine, 64-bit",
}


@pytest.fixture
def proton(tmp_path):
    folder = tmp_path / "proton"

    for name, data in PROTON_D3D9.items():
        (folder / "files" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "files" / name).write_bytes(data)

    return folder


def d3d9(paths, folder):
    return paths.drive_c / "windows" / folder / "d3d9.dll"


def put(paths, proton, graphics, events=None):
    ctx = context(
        paths, events.append if events is not None else None, config=Config(graphics=graphics), proton=str(proton)
    )
    GameEnvironment(paths).put_d3d9(ctx)


@pytest.mark.parametrize(
    "graphics, own, x86_64", [("vulkan", fake_dxvk, b"DXVK, 64-bit"), ("opengl", fake_wine_d3d9, b"Wine, 64-bit")]
)
def test_each_graphics_gets_its_own_d3d9_once_the_32_bit_one_with_the_pattern(paths, proton, graphics, own, x86_64):
    make_prefix(paths)
    events = []

    put(paths, proton, graphics, events)

    games = d3d9(paths, "syswow64")
    source = proton / "files" / ("lib/wine/dxvk" if graphics == "vulkan" else "lib/wine") / "x86_64-windows/d3d9.dll"
    assert games.read_bytes() == OverlayPattern.with_pattern(own())
    assert overlay_hooks(load(games.read_bytes(), IMAGE_BASE), IMAGE_BASE) is not None
    assert d3d9(paths, "system32").read_bytes() == x86_64
    assert stat.S_IMODE(games.stat().st_mode) == 0o755
    assert events == [
        Log(f"Added what the Arena's in-game overlay looks for to {games}."),
        Log(f"Copied {source} to {d3d9(paths, 'system32')}."),
    ]
    assert sorted(p.name for p in games.parent.iterdir()) == ["d3d9.dll"]

    events.clear()
    put(paths, proton, graphics, events)

    assert events == []


def test_a_switch_of_graphics_swaps_them(paths, proton):
    make_prefix(paths)

    for graphics, own in (("vulkan", fake_dxvk), ("opengl", fake_wine_d3d9), ("vulkan", fake_dxvk)):
        put(paths, proton, graphics)

        assert d3d9(paths, "syswow64").read_bytes() == OverlayPattern.with_pattern(own())


def test_switching_the_graphics_swaps_them_at_once(env, paths, proton):
    make_prefix(paths)
    ctx = context(paths, [].append, config=Config(protonpath=str(proton)), proton=None)

    GameEnvironment(paths).set_graphics(ctx, "opengl")

    assert d3d9(paths, "syswow64").read_bytes() == OverlayPattern.with_pattern(fake_wine_d3d9())


def test_without_protons_own_files_dxvk_gets_the_pattern_where_it_is(paths, tmp_path):
    games = d3d9(paths, "syswow64")
    games.parent.mkdir(parents=True)
    games.write_bytes(fake_dxvk())
    events = []

    put(paths, tmp_path / "no-proton", "opengl", events)

    assert games.read_bytes() == fake_dxvk()
    assert events == []

    put(paths, tmp_path / "no-proton", "vulkan", events)

    assert games.read_bytes() == OverlayPattern.with_pattern(fake_dxvk())
    assert events == [Log(f"Added what the Arena's in-game overlay looks for to {games}.")]

    games.unlink()
    events.clear()
    put(paths, tmp_path / "no-proton", "vulkan", events)

    assert not games.exists()
    assert events == []


def test_a_d3d9_that_cannot_get_the_pattern_is_still_put_there_and_said(paths, proton):
    (proton / "files/lib/wine/i386-windows/d3d9.dll").write_bytes(fake_wine_d3d9(symbol=False))
    events = []

    put(paths, proton, "opengl", events)

    games = d3d9(paths, "syswow64")
    assert games.read_bytes() == fake_wine_d3d9(symbol=False)  # Wine's mark is kept, so Wine loads its own
    assert events[:2] == [
        Warn(
            f"Could not prepare {games} for the Arena's in-game overlay: it is neither DXVK's nor Wine's. {CONSEQUENCE}"
        ),
        Log(f"Copied {proton / 'files/lib/wine/i386-windows/d3d9.dll'} to {games}."),
    ]


def test_a_damaged_dxvk_where_it_is_is_a_warning_and_is_left_as_it_is(paths, tmp_path):
    games = d3d9(paths, "syswow64")
    games.parent.mkdir(parents=True)
    games.write_bytes(fake_dxvk()[:0x1500])
    events = []

    put(paths, tmp_path / "no-proton", "vulkan", events)

    assert [type(event) for event in events] == [Warn]
    assert games.read_bytes() == fake_dxvk()[:0x1500]


# The first setup's graphics backend


@pytest.fixture
def probe(monkeypatch):
    answer = {"value": ("opengl", "no graphics card with Vulkan was found"), "env": None}

    def fake_probe(extra_env=None):
        answer["env"] = extra_env
        return answer["value"]

    monkeypatch.setattr(Graphics, "probe", fake_probe)
    return answer


def test_the_first_setup_saves_what_the_computer_suits(paths, probe):
    events = []

    ctx = context(paths, events.append)
    GameEnvironment(paths).detect_graphics(ctx)
    config = ctx.config

    assert (config.graphics, config.graphics_chosen) == ("opengl", True)
    assert ConfigFile(paths.config).load({}).graphics == "opengl"
    assert logs(events) == ["Graphics: OpenGL (WineD3D) (no graphics card with Vulkan was found)."]


def test_a_chosen_backend_is_kept(paths, probe):
    config = Config(graphics="vulkan", graphics_chosen=True)

    ctx = context(paths, config=config)
    GameEnvironment(paths).detect_graphics(ctx)
    assert ctx.config is config
    assert not paths.config.exists()


def test_an_existing_game_environment_is_left_as_it_is(paths, probe):
    make_prefix(paths)

    ctx = context(paths)
    GameEnvironment(paths).detect_graphics(ctx)
    assert ctx.config == Config()
    assert not paths.config.exists()


def test_a_probe_that_fails_changes_nothing(paths, probe):
    probe["value"] = ("unknown", "could not check Vulkan")

    ctx = context(paths)
    GameEnvironment(paths).detect_graphics(ctx)
    assert ctx.config == Config()
    assert not paths.config.exists()


def test_detect_graphics_passes_gpu_selection_env_to_probe(tmp_path, paths, probe, monkeypatch):
    executable(
        tmp_path / "bin" / "lspci",
        "#!/bin/sh\n"
        "printf '%s\\n' "
        "'00:02.0 VGA compatible controller [0300]: Intel Iris Xe [8086:46a6]' "
        "'01:00.0 Display controller [0380]: AMD Radeon RX 6600M [1002:73ff]'\n",
    )
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    ctx = context(paths, config=Config(gpu="integrated"))
    GameEnvironment(paths).detect_graphics(ctx)

    assert probe["env"] == {"DRI_PRIME": "0", "MESA_VK_DEVICE_SELECT": "8086:46a6!"}


# The player's switch

SAVED_NEW = "Saved for this game environment."
LATER = "The game environment will be created with it."
APPLYING = "Applying prefix settings."
AGAIN = "The settings were applied again."
NEXT_TIME = "The change applies the next time you open a program."

# (ready, saved, wanted): what the switch says. Without a game environment nothing runs; with one the settings for the
# wanted backend are applied again.
SWITCHES = {
    (False, None, "vulkan"): ["Already using Vulkan (DXVK).", LATER],
    (False, None, "opengl"): [f"Graphics: OpenGL (WineD3D). {SAVED_NEW}", LATER],
    (False, "vulkan", "vulkan"): ["Already using Vulkan (DXVK).", LATER],
    (False, "vulkan", "opengl"): [f"Graphics: OpenGL (WineD3D). {SAVED_NEW}", LATER],
    (False, "opengl", "vulkan"): [f"Graphics: Vulkan (DXVK). {SAVED_NEW}", LATER],
    (False, "opengl", "opengl"): ["Already using OpenGL (WineD3D).", LATER],
    (True, None, "vulkan"): ["Already using Vulkan (DXVK).", APPLYING, AGAIN],
    (True, None, "opengl"): [f"Graphics: OpenGL (WineD3D). {SAVED_NEW}", APPLYING, NEXT_TIME],
    (True, "vulkan", "vulkan"): ["Already using Vulkan (DXVK).", APPLYING, AGAIN],
    (True, "vulkan", "opengl"): [f"Graphics: OpenGL (WineD3D). {SAVED_NEW}", APPLYING, NEXT_TIME],
    (True, "opengl", "vulkan"): [f"Graphics: Vulkan (DXVK). {SAVED_NEW}", APPLYING, NEXT_TIME],
    (True, "opengl", "opengl"): ["Already using OpenGL (WineD3D).", APPLYING, AGAIN],
}


@pytest.mark.parametrize("ready,saved,wanted", list(SWITCHES))
def test_switching(env, paths, ready, saved, wanted):
    if ready:
        make_prefix(paths)

    paths.base.mkdir(parents=True, exist_ok=True)
    start = f"BFME_NVIDIA=1\n# keep me\nBFME_GRAPHICS={saved}\n" if saved else "BFME_NVIDIA=1\n# keep me\n"
    paths.config.write_text(start)
    events = []

    ctx = context(paths, events.append, config=ConfigFile(paths.config).load({}))
    GameEnvironment(paths).set_graphics(ctx, wanted)
    config = ctx.config

    assert logs(events) == SWITCHES[(ready, saved, wanted)]
    assert paths.config.read_text() == f"BFME_NVIDIA=1\n# keep me\nBFME_GRAPHICS={wanted}\n"

    if ready:
        assert umu_calls(env) == [IMPORT]
        assert Path(env["REG_COPY"]).read_bytes().decode("ascii") == REG_FILE[wanted]
    else:
        assert umu_calls(env) == []

    assert (config.graphics, config.graphics_chosen) == (wanted, True)


def test_an_unknown_backend_is_refused(paths):
    with pytest.raises(SetupError, match="Unknown graphics backend: direct3d."):
        GameEnvironment(paths).set_graphics(context(paths), "direct3d")


# Deleting it


def test_reset_ends_the_wine_session_and_deletes_the_prefix(tmp_path, env, paths):
    make_prefix(paths)
    log = tmp_path / "wineserver.log"
    executable(tmp_path / "my-proton/files/bin/wineserver", f"#!/bin/sh\necho \"$*\" >> '{log}'\n")
    events = []

    GameEnvironment(paths).reset(context(paths, events.append, config=Config(protonpath=str(tmp_path / "my-proton"))))

    assert not paths.prefix.exists()
    assert log.read_text() == "-k\n-w\n"
    assert logs(events) == ["Prefix deleted."]
    assert paths.base.exists()


# Repairing it


def test_stale_markers_match_program_installing_markers():
    from bfme_wizard.engine.programs import AgeOfTheRing, AioLauncher

    assert set(GameEnvironment.STALE_MARKERS) == {AioLauncher.INSTALLING, AgeOfTheRing.INSTALLING}


def test_repair_fixes_prefix_settings_overlay_cache_and_markers_without_deleting_games(tmp_path, env, paths, proton):
    make_prefix(paths)
    # Existing games, Age of the Ring, user saves/maps/replays and Options.ini that must never be deleted.
    bfme2_file = paths.drive_c / "BFME2/lotrbfme2.exe"
    aotr_file = paths.drive_c / "AgeoftheRing/AotR_Launcher.exe"
    options_file = paths.roaming / "My Battle for Middle-earth II Files/Options.ini"
    save_file = paths.roaming / "My Battle for Middle-earth II Files/Save/campaign.BfME2Save"
    replay_file = paths.roaming / "My Battle for Middle-earth II Files/Replays/match.BfME2Replay"
    for path, content in (
        (bfme2_file, b"bfme2-data"),
        (aotr_file, b"aotr-data"),
        (options_file, b"Resolution = 1920 1080\n"),
        (save_file, b"save-bytes"),
        (replay_file, b"replay-bytes"),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    # Stale markers, leftover Proton extraction dir, existing settings marker, unpatched d3d9.dll, corrupt shader cache.
    (paths.prefix / ".bfme-aio-launcher-installing").touch()
    (paths.prefix / ".bfme-aotr-installing").touch()
    (paths.prefix / f".bfme-settings-v{GameEnvironment.SETTINGS_VERSION}").write_text("vulkan\n")
    extracting = paths.base / "proton/.extracting"
    extracting.mkdir(parents=True)
    (extracting / "partial").write_text("leftover")
    cache = paths.base / "dxvk-cache"
    cache.mkdir(parents=True)
    (cache / "game.dxvk-cache").write_bytes(b"corrupt")
    games_d3d9 = d3d9(paths, "syswow64")
    games_d3d9.parent.mkdir(parents=True, exist_ok=True)
    games_d3d9.write_bytes(fake_dxvk())

    wineserver_log = tmp_path / "wineserver.log"
    executable(proton / "files/bin/wineserver", f"#!/bin/sh\necho \"$*\" >> '{wineserver_log}'\n")
    events = []
    ctx = context(paths, events.append, config=Config(graphics="vulkan", protonpath=str(proton)), proton=str(proton))

    GameEnvironment(paths).repair(ctx)

    # Wine session ended cleanly, stale markers and shader cache removed, settings forced, d3d9 patched & copied.
    assert wineserver_log.read_text() == "-k\n-w\n"
    assert not (paths.prefix / ".bfme-aio-launcher-installing").exists()
    assert not (paths.prefix / ".bfme-aotr-installing").exists()
    assert not extracting.exists()
    assert not cache.exists()
    assert umu_calls(env) == [IMPORT]
    assert games_d3d9.read_bytes() == OverlayPattern.with_pattern(fake_dxvk())
    assert d3d9(paths, "system32").read_bytes() == b"DXVK, 64-bit"

    # All player data, games, Age of the Ring, saves, replays and Options.ini stayed intact.
    assert bfme2_file.read_bytes() == b"bfme2-data"
    assert aotr_file.read_bytes() == b"aotr-data"
    assert options_file.read_bytes() == b"Resolution = 1920 1080\n"
    assert save_file.read_bytes() == b"save-bytes"
    assert replay_file.read_bytes() == b"replay-bytes"


def test_repair_creates_or_finishes_an_unfinished_prefix_without_deleting_drive_c(env, paths, proton):
    (paths.drive_c / "BFME2").mkdir(parents=True)
    (paths.drive_c / "BFME2/game.dat").write_text("keep")
    (paths.prefix / GameEnvironment.CREATING_MARKER).touch()
    ctx = context(paths, [].append, config=Config(graphics="vulkan", protonpath=str(proton)), proton=str(proton))

    GameEnvironment(paths).repair(ctx)

    assert GameEnvironment(paths).ready()
    assert not (paths.prefix / GameEnvironment.CREATING_MARKER).exists()
    assert umu_calls(env) == ["", IMPORT]
    assert (paths.drive_c / "BFME2/game.dat").read_text() == "keep"
    assert d3d9(paths, "syswow64").read_bytes() == OverlayPattern.with_pattern(fake_dxvk())


def test_repair_stops_when_cancelled(env, paths, proton):
    make_prefix(paths)
    cancel = threading.Event()
    cancel.set()
    ctx = context(paths, [].append, cancel=cancel, config=Config(protonpath=str(proton)), proton=str(proton))

    with pytest.raises(JobCancelled):
        GameEnvironment(paths).repair(ctx)

    assert umu_calls(env) == []


# The graphics card


@pytest.mark.parametrize(
    "option, value, key, field",
    [
        ("gpu", "integrated", "BFME_GPU", "gpu"),
    ],
)
def test_the_card_is_only_saved(env, paths, option, value, key, field):
    make_prefix(paths)
    paths.base.mkdir(parents=True, exist_ok=True)

    ctx = context(paths)
    GameEnvironment(paths).set_option(ctx, option, value)
    config = ctx.config

    assert getattr(config, field) == value
    assert paths.config.read_text() == f"{key}={value}\n"
    assert umu_calls(env) == []  # they apply when a program opens


@pytest.mark.parametrize(
    "option, value, message",
    [
        ("gpu", "nvidia", "Graphics card cannot be nvidia."),
        ("vsync", 1, "Unknown setting: vsync."),
    ],
)
def test_a_wrong_setting_is_refused(paths, option, value, message):
    with pytest.raises(SetupError, match=message):
        GameEnvironment(paths).set_option(context(paths), option, value)

    assert not paths.config.exists()


# The FPS counter: DXVK_HUD=fps in BFME_EXTRA_ENV


def test_the_fps_counter_is_added_to_the_extra_environment_and_keeps_the_rest(paths):
    paths.base.mkdir(parents=True)
    paths.config.write_text('BFME_EXTRA_ENV="WINEDEBUG=-all"\n')

    ctx = context(paths, config=ConfigFile(paths.config).load({}))
    GameEnvironment(paths).set_option(ctx, "fps-counter", 1)
    config = ctx.config

    assert paths.config.read_text() == "BFME_EXTRA_ENV=WINEDEBUG=-all DXVK_HUD=fps\n"
    assert config.extra_env == {"WINEDEBUG": "-all", "DXVK_HUD": "fps"}
    assert GameEnvironment.fps_counter_on(config)
    assert ConfigFile(paths.config).load({}).extra_env == {"WINEDEBUG": "-all", "DXVK_HUD": "fps"}


def test_turning_it_off_removes_any_dxvk_hud_and_only_that(paths):
    paths.base.mkdir(parents=True)
    paths.config.write_text('BFME_EXTRA_ENV="DXVK_HUD=full WINEDEBUG=-all"\n')
    config = ConfigFile(paths.config).load({})
    assert GameEnvironment.fps_counter_on(config)  # any DXVK_HUD counts as on

    ctx = context(paths, config=config)
    GameEnvironment(paths).set_option(ctx, "fps-counter", 0)
    config = ctx.config

    assert paths.config.read_text() == "BFME_EXTRA_ENV=WINEDEBUG=-all\n"
    assert not GameEnvironment.fps_counter_on(config)


def test_turning_it_off_with_nothing_else_leaves_it_empty(paths):
    paths.base.mkdir(parents=True)
    paths.config.write_text("BFME_EXTRA_ENV=DXVK_HUD=fps\n")

    events = []
    ctx = context(paths, events.append, config=ConfigFile(paths.config).load({}))
    GameEnvironment(paths).set_option(ctx, "fps-counter", 0)
    config = ctx.config

    assert paths.config.read_text() == "BFME_EXTRA_ENV=\n"
    assert config.extra_env == {}
    assert logs(events)[0] == "FPS counter: off. Saved for this game environment."


@pytest.mark.parametrize(
    "extra_env,expected",
    [
        ({}, False),
        ({"DXVK_HUD": ""}, False),
        ({"DXVK_HUD": "   "}, False),
        ({"DXVK_HUD": "0"}, False),
        ({"DXVK_HUD": "none"}, False),
        ({"DXVK_HUD": "NONE"}, False),
        ({"DXVK_HUD": "false"}, False),
        ({"DXVK_HUD": "False"}, False),
        ({"DXVK_HUD": "fps"}, True),
        ({"DXVK_HUD": "1"}, True),
        ({"DXVK_HUD": "fps,frametimes"}, True),
        ({"DXVK_HUD": "full"}, True),
        ({"DXVK_HUD": "frametimes"}, True),
    ],
)
def test_fps_counter_on_handles_disabled_and_custom_dxvk_hud_values(extra_env, expected):
    assert GameEnvironment.fps_counter_on(Config(extra_env=extra_env)) is expected


@pytest.mark.parametrize(
    "initial,expected",
    [
        ("0", "fps"),
        ("", "fps"),
        ("none", "fps"),
        ("FALSE", "fps"),
        ("frametimes", "frametimes,fps"),
        ("devinfo,gpuload", "devinfo,gpuload,fps"),
        ("fps,frametimes", "fps,frametimes"),
        ("full", "full"),
        ("1", "1"),
    ],
)
def test_turning_fps_counter_on_preserves_custom_dxvk_hud_tokens_and_replaces_off_values(paths, initial, expected):
    paths.base.mkdir(parents=True)
    config = Config(extra_env={"WINEDEBUG": "-all", "DXVK_HUD": initial})

    ctx = context(paths, config=config)
    GameEnvironment(paths).set_option(ctx, "fps-counter", 1)

    assert ctx.config.extra_env == {"WINEDEBUG": "-all", "DXVK_HUD": expected}
    assert GameEnvironment.fps_counter_on(ctx.config)
    assert ConfigFile(paths.config).load({}).extra_env == {"WINEDEBUG": "-all", "DXVK_HUD": expected}


def test_toggling_fps_counter_round_trips_extra_env_values_with_spaces(paths):
    paths.base.mkdir(parents=True)
    paths.config.write_text('BFME_EXTRA_ENV=DXVK_CONFIG="d3d9.maxFrameRate = 60" PROTON_LOG_DIR="/tmp/my logs"\n')

    ctx = context(paths, config=ConfigFile(paths.config).load({}))
    GameEnvironment(paths).set_option(ctx, "fps-counter", 1)

    assert paths.config.read_text() == (
        "BFME_EXTRA_ENV=DXVK_CONFIG='d3d9.maxFrameRate = 60' PROTON_LOG_DIR='/tmp/my logs' DXVK_HUD=fps\n"
    )
    reloaded = ConfigFile(paths.config).load({})
    assert reloaded.extra_env == {
        "DXVK_CONFIG": "d3d9.maxFrameRate = 60",
        "PROTON_LOG_DIR": "/tmp/my logs",
        "DXVK_HUD": "fps",
    }

    ctx_off = context(paths, config=reloaded)
    GameEnvironment(paths).set_option(ctx_off, "fps-counter", 0)

    assert paths.config.read_text() == (
        "BFME_EXTRA_ENV=DXVK_CONFIG='d3d9.maxFrameRate = 60' PROTON_LOG_DIR='/tmp/my logs'\n"
    )
    assert ConfigFile(paths.config).load({}).extra_env == {
        "DXVK_CONFIG": "d3d9.maxFrameRate = 60",
        "PROTON_LOG_DIR": "/tmp/my logs",
    }
