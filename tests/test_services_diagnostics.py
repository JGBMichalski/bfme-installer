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
