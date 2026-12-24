"""services.diagnostics: the report Copy diagnostics makes, and where the logs are."""

import time
from pathlib import Path

from bfme_wizard.control.model import SetupModel
from bfme_wizard.engine.events import Check, Fix
from bfme_wizard.engine.overlay_pattern import OverlayPattern
from bfme_wizard.engine.paths import Paths
from bfme_wizard.services.diagnostics import Diagnostics
from tests.fake_dll import fake_dxvk, fake_wine_d3d9
from tests.helpers import status


def feed(model, *events):
    for event in events:
        model.feed_event(event)


# Diagnostics


def test_report_has_the_version_checks_fixes_and_log_tails(tmp_path):
    logs = tmp_path
    (logs / "aio-launcher-20260101-000000.log").write_text("old\n")
    time.sleep(0.02)
    (logs / "aio-launcher-20260102-000000.log").write_text("\n".join(f"line {i}" for i in range(100)))
    (logs / "arena-20260101-000000.log").write_text("arena says hi\n")
    m = SetupModel()
    m.status = status("aio-launcher", "arena", "bfme2", prefix_ready=True)
    feed(m, Check("cpu", "ok", "x86_64 processor"), Check("f", "fail", "parts missing"), Fix("f", "flatpak install X"))
    report = Diagnostics(logs).report("0.2.9", m)
    for expected in (
        "Version: 0.2.9",
        "Runner: proton",
        "Graphics: Vulkan (DXVK)",
        "Setup: prefix ready, aio-launcher installed, arena installed",
        "BFME 2 installed",
        "BFME missing",
        "[FAILED] parts missing",
        "fix: flatpak install X",
        "[ok] x86_64 processor",
        "--- latest AIO Launcher log (aio-launcher-20260102-000000.log",
        "line 99",
        "arena says hi",
        "--- no prefix creation log ---",
    ):
        assert expected in report
    assert "line 59" not in report  # only the last 40 lines
    assert "old\n" not in report  # only the newest log


def test_the_report_names_the_graphics_backend(tmp_path):
    m = SetupModel()
    m.status = status(graphics="opengl")
    report = Diagnostics(tmp_path).report("dev", m)
    assert "Graphics: OpenGL (WineD3D)" in report


def test_the_report_says_whether_the_arenas_overlay_can_start(tmp_path):
    paths = Paths(tmp_path / "data")
    dll = OverlayPattern(paths).dll
    dll.parent.mkdir(parents=True)
    dll.write_bytes(fake_dxvk())
    m = SetupModel()
    m.status = status(prefix_ready=True)

    assert "Arena overlay: not added yet (DXVK's d3d9.dll)\n" in Diagnostics(paths.logs, paths=paths).report("dev", m)

    dll.write_bytes(OverlayPattern.with_pattern(fake_wine_d3d9()))
    assert "Arena overlay: ready (Wine's d3d9.dll)\n" in Diagnostics(paths.logs, paths=paths).report("dev", m)
    assert "Arena overlay: unknown\n" in Diagnostics(paths.logs).report("dev", m)


def test_the_report_names_custom_storage_and_its_state(tmp_path):
    ext = tmp_path / "ext"
    ext.mkdir()
    m = SetupModel()

    assert "Storage: default\n" in Diagnostics(tmp_path, paths=Paths(tmp_path / "data")).report("dev", m)
    report_ext = Diagnostics(tmp_path, paths=Paths(tmp_path / "data", ext)).report("dev", m)
    assert f"Storage: {ext}" in report_ext

    missing = tmp_path / "unplugged"
    report_missing = Diagnostics(tmp_path, paths=Paths(tmp_path / "data", missing)).report("dev", m)
    assert f"Storage: {missing} (not connected)\n" in report_missing
    assert "Arena overlay: unknown (storage not connected)\n" in report_missing


def test_a_report_before_any_check_or_log_still_works(tmp_path):
    report = Diagnostics(tmp_path).report("dev", SetupModel())
    assert "(not run yet)" in report
    assert "--- no AIO Launcher log ---" in report


def test_the_report_says_what_computer_it_came_from(tmp_path):
    report = Diagnostics(tmp_path).report(
        "dev", SetupModel(), system=["Desktop: KDE, wayland session", "Graphics card: NVIDIA X"]
    )
    assert "Desktop: KDE, wayland session\nGraphics card: NVIDIA X\n" in report


def test_system_lines_name_the_session_and_the_desktop():
    lines = Diagnostics(Path("/nowhere"), {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE"}).system_lines()
    assert "Desktop: KDE, wayland session" in lines
    assert any(line.startswith("Graphics card: ") for line in lines)
    assert any(line.startswith("NVIDIA driver: ") for line in lines)
    assert any(line.startswith("Vulkan: ") for line in lines)


def test_system_lines_guess_the_session_without_a_session_type():
    assert "Desktop: unknown, x11 session" in Diagnostics(Path("/nowhere"), {"DISPLAY": ":0"}).system_lines()
    assert (
        "Desktop: unknown, wayland session"
        in Diagnostics(Path("/nowhere"), {"WAYLAND_DISPLAY": "wayland-0"}).system_lines()
    )
    assert "Desktop: unknown, unknown session" in Diagnostics(Path("/nowhere"), {}).system_lines()


def test_log_helpers(tmp_path):
    d = tmp_path
    assert Diagnostics(d).newest_log("x") is None
    assert Diagnostics(d).any_log() is None
    assert Diagnostics(d / "missing").any_log() is None
    (d / "prefix-create.log").write_text("a\nb\nc")
    assert Diagnostics(d).newest_log("prefix-create").name == "prefix-create.log"
    assert Diagnostics(d).any_log().name == "prefix-create.log"
    assert Diagnostics(d).tail(d / "prefix-create.log", 2) == "b\nc"
    assert "could not read" in Diagnostics(d).tail(d / "nope.log")


def test_system_lines_probes_vulkan_with_configured_gpu_and_runs_lspci_once(tmp_path, monkeypatch):
    from bfme_wizard.engine.graphics import Graphics

    calls = tmp_path / "lspci.calls"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    lspci = bin_dir / "lspci"
    lspci.write_text(
        f"#!/bin/sh\necho call >> '{calls}'\n"
        "printf '%s\\n' "
        "'00:02.0 VGA compatible controller [0300]: Intel Iris Xe [8086:46a6]' "
        "'01:00.0 Display controller [0380]: AMD Radeon RX 6600M [1002:73ff]'\n"
    )
    lspci.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))

    seen = []

    def fake_probe(extra_env=None):
        seen.append(extra_env)
        return "vulkan", "Vulkan 1.4 on Intel Iris Xe"

    monkeypatch.setattr(Graphics, "probe", fake_probe)

    paths = Paths(tmp_path / "data")
    paths.base.mkdir()
    paths.config.write_text("BFME_GPU=integrated\n")

    lines = Diagnostics(paths.logs, {}, paths=paths).system_lines()

    assert "Vulkan: Vulkan 1.4 on Intel Iris Xe (suits Vulkan)" in lines
    assert seen == [{"DRI_PRIME": "0", "MESA_VK_DEVICE_SELECT": "8086:46a6!"}]
    assert calls.read_text().splitlines() == ["call"]


def test_report_uses_models_gpu_selection_for_vulkan_probe(tmp_path, monkeypatch):
    from bfme_wizard.engine.graphics import Graphics

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    lspci = bin_dir / "lspci"
    lspci.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' "
        "'00:02.0 VGA compatible controller [0300]: Intel Iris Xe [8086:46a6]' "
        "'01:00.0 Display controller [0380]: AMD Radeon RX 6600M [1002:73ff]'\n"
    )
    lspci.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))

    seen = []
    monkeypatch.setattr(Graphics, "probe", lambda extra_env=None: (seen.append(extra_env), ("vulkan", "Vulkan 1.4"))[1])

    model = SetupModel()
    model.status = status(gpu="dedicated")
    Diagnostics(tmp_path).report("dev", model)

    assert seen == [{"DRI_PRIME": "1", "MESA_VK_DEVICE_SELECT": "1002:73ff!"}]


def test_report_includes_all_programs_tools_and_active_config_with_secret_redaction(tmp_path):
    paths = Paths(tmp_path / "data")
    paths.base.mkdir()
    paths.config.write_text(
        "BFME_GPU=integrated\n"
        "BFME_PROTONPATH=GE-Proton10-1\n"
        'BFME_EXTRA_ENV="DXVK_HUD=fps WINEDEBUG=-all API_TOKEN=supersecret MY_PASSWORD=hunter2 '
        'HTTP_PROXY=http://alice:pass@proxy.local CUSTOM_URL=https://bob:pw@example.com/api"\n'
    )
    m = SetupModel()
    m.status = status("aio-launcher", "aotr", "workshop", prefix_ready=True, gpu="integrated", fps_counter=True)

    report = Diagnostics(paths.logs, environ={}, paths=paths).report("3.2.0", m, system=["Desktop: GNOME"])

    assert (
        "Setup: prefix ready, aio-launcher installed, arena missing, aotr installed, "
        "workshop installed, mission-control missing\n" in report
    )
    assert "GPU: integrated\n" in report
    assert "FPS counter: on\n" in report
    assert "Proton: GE-Proton10-1\n" in report
    assert "DXVK_HUD=fps" in report
    assert "WINEDEBUG=-all" in report
    assert "API_TOKEN=<redacted>" in report
    assert "MY_PASSWORD=<redacted>" in report
    assert "HTTP_PROXY=<redacted>" in report
    assert "CUSTOM_URL=<redacted>" in report
    for leaked in ("supersecret", "hunter2", "alice:pass", "bob:pw"):
        assert leaked not in report


def test_report_lists_unknown_for_every_program_before_status_and_marks_default_proton(tmp_path):
    from bfme_wizard.engine.config import DEFAULT_PROTONPATH

    report = Diagnostics(tmp_path, environ={}).report("dev", SetupModel(), system=["Desktop: KDE"])

    assert (
        "Setup: prefix unknown, aio-launcher unknown, arena unknown, aotr unknown, "
        "workshop unknown, mission-control unknown\n" in report
    )
    assert f"Proton: {DEFAULT_PROTONPATH} (default)\n" in report
    assert "Extra env: none\n" in report


def test_report_includes_optional_logs_only_when_present(tmp_path):
    logs = tmp_path
    (logs / "aotr-20260103-120000.log").write_text("aotr launched\n")
    (logs / "aotr-unpack.log").write_text("unpacked ok\n")
    (logs / "aotr-install.log").write_text("install started\n")
    (logs / "aotr-installer.log").write_text("inno done\n")
    (logs / "aio-launcher-setup.log").write_text("setup finished\n")
    (logs / "prefix-settings.log").write_text("reg imported\n")
    (logs / "workshop-20260104-090000.log").write_text("workshop running\n")
    # mission-control log intentionally absent

    report = Diagnostics(logs, environ={}).report("dev", SetupModel(), system=["Desktop: KDE"])

    for expected in (
        "--- latest AIO Launcher setup log (aio-launcher-setup.log",
        "setup finished",
        "--- latest prefix settings log (prefix-settings.log",
        "reg imported",
        "--- latest Age of the Ring log (aotr-20260103-120000.log",
        "aotr launched",
        "--- latest Age of the Ring unpack log (aotr-unpack.log",
        "unpacked ok",
        "--- latest Age of the Ring install log (aotr-install.log",
        "install started",
        "--- latest Age of the Ring installer log (aotr-installer.log",
        "inno done",
        "--- latest Workshop Studio log (workshop-20260104-090000.log",
        "workshop running",
    ):
        assert expected in report

    assert "Mission Control log" not in report


def test_report_includes_arena_diagnostics_and_never_reads_login_files(tmp_path):
    from bfme_wizard.engine.games import GAMES
    from bfme_wizard.engine.programs import ARENA

    paths = Paths(tmp_path / "data")
    paths.logs.mkdir(parents=True)

    # Install BFME 2 (with dinput8.dll + arenaapilog.txt) and RotWK (without dinput8.dll).
    by_key = {game.key: game for game in GAMES}
    bfme2_dir = by_key["bfme2"].game_dir(paths)
    bfme2_dir.mkdir(parents=True)
    (bfme2_dir / by_key["bfme2"].exe).write_bytes(b"MZ")
    (bfme2_dir / "DINPUT8.DLL").write_bytes(b"MZ")
    (bfme2_dir / "arenaapilog.txt").write_text("api init\napi match started\n")

    rotwk_dir = by_key["rotwk"].game_dir(paths)
    rotwk_dir.mkdir(parents=True)
    (rotwk_dir / by_key["rotwk"].exe).write_bytes(b"MZ")

    # Arena log with Wine errors pushed before the last 40 lines.
    arena_lines = ["0024:err:module:import_dll Library foo.dll not found"] + [f"trace line {i}" for i in range(60)]
    (paths.logs / "arena-20260105-000000.log").write_text("\n".join(arena_lines) + "\n")

    # Arena error files + sensitive login/token files that must NEVER be read.
    arena_dir = ARENA.folder(paths)
    errors_dir = arena_dir / "Data" / "Errors"
    errors_dir.mkdir(parents=True)
    (errors_dir / "old.txt").write_text("old error\n")
    time.sleep(0.02)
    (errors_dir / "crash-2026.txt").write_text("NullReferenceException in MatchLauncher\n")
    (errors_dir / "login-token.txt").write_text("SUPER_SECRET_IN_ERRORS\n")
    (arena_dir / "Data" / "auth.json").write_text('{"token": "SUPER_SECRET_AUTH"}\n')
    (arena_dir / "login.txt").write_text("SUPER_SECRET_LOGIN\n")

    m = SetupModel()
    m.status = status("aio-launcher", "arena", "bfme2", "rotwk", prefix_ready=True)
    report = Diagnostics(paths.logs, environ={}, paths=paths).report("dev", m, system=["Desktop: KDE"])

    assert "Arena dinput8.dll: BFME 2 present, Rise of the Witch-king missing\n" in report
    assert "--- Arena Wine errors (arena-20260105-000000.log, last 40 lines) ---" in report
    assert "0024:err:module:import_dll Library foo.dll not found" in report
    assert "--- BFME 2 arenaapilog.txt (last 40 lines) ---" in report
    assert "api match started" in report
    assert "--- latest Arena error file (crash-2026.txt, last 40 lines) ---" in report
    assert "NullReferenceException in MatchLauncher" in report
    assert "old error" not in report
    for secret in ("SUPER_SECRET_AUTH", "SUPER_SECRET_LOGIN", "SUPER_SECRET_IN_ERRORS"):
        assert secret not in report


def test_report_automatically_redacts_home_directory_across_all_sections(tmp_path):
    fake_home = tmp_path / "var_home" / "alice"
    fake_home.mkdir(parents=True)
    home_link = tmp_path / "home" / "alice"
    home_link.parent.mkdir(parents=True)
    home_link.symlink_to(fake_home)

    storage_dir = home_link / "Games" / "BFME"
    storage_dir.mkdir(parents=True)
    paths = Paths(home_link / ".local/share/bfme-installer", storage_dir)
    paths.base.mkdir(parents=True)
    paths.logs.mkdir(parents=True)
    paths.config.write_text(f"BFME_PROTONPATH={home_link}/Proton/custom\n")
    win_home = str(home_link).replace("/", "\\")
    (paths.logs / "arena-20260105-000000.log").write_text(
        f"Loading {home_link}/prefix/drive_c/game.exe\n"
        f"Realpath {fake_home}/secret-dir/file\n"
        f"Wine path Z:{win_home}\\BFME\\mod.big\n"
        f"Other user {home_link}2/untouched\n"
    )

    m = SetupModel()
    m.status = status("arena", prefix_ready=True, storage_path=str(storage_dir))
    feed(m, Check("disk", "warn", f"less than 30 GB free ({storage_dir})"))

    report = Diagnostics(paths.logs, environ={"HOME": str(home_link)}, paths=paths).report(
        "dev", m, system=["Desktop: KDE"]
    )

    assert str(home_link) + "/" not in report
    assert str(fake_home) + "/" not in report
    assert win_home not in report
    assert "Storage: ~/Games/BFME" in report
    assert "Proton: ~/Proton/custom\n" in report
    assert "Loading ~/prefix/drive_c/game.exe" in report
    assert "Realpath ~/secret-dir/file" in report
    assert "Wine path Z:\\~\\BFME\\mod.big" in report
    assert f"Other user {home_link}2/untouched" in report
    assert "less than 30 GB free (~/Games/BFME)" in report
