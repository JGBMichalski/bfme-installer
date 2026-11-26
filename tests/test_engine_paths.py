"""engine.paths: where everything lives."""

from pathlib import Path

from bfme_wizard.engine.paths import Paths
from bfme_wizard.engine.programs import AIO_LAUNCHER, AOTR, ARENA, program


def test_data_dir():
    assert Paths.data_dir({"BFME_HOME": "/x/y", "XDG_DATA_HOME": "/d"}) == Path("/x/y")
    assert Paths.data_dir({"XDG_DATA_HOME": "/d"}) == Path("/d/bfme-installer")
    assert Paths.data_dir({"HOME": "/h"}) == Path("/h/.local/share/bfme-installer")


def test_the_menu_folder_is_the_hosts_even_in_the_flatpak():
    assert Paths.menu_dir({"HOME": "/h", "XDG_DATA_HOME": "/h/.var/app/x/data"}) == Path("/h/.local/share/applications")


def test_proton_layout():
    p = Paths.of({"BFME_HOME": "/b"})
    assert p.config == Path("/b/config.env")
    assert p.downloads == Path("/b/downloads")
    assert p.logs == Path("/b/logs")
    assert p.prefix == Path("/b/prefix")
    assert AOTR.unpack_dir(p) == Path("/b/downloads/aotr")
    roaming = "/b/prefix/drive_c/users/steamuser/AppData/Roaming"
    assert AIO_LAUNCHER.exe(p) == Path(f"{roaming}/BFME All In One Launcher/AllInOneLauncher.exe")
    assert ARENA.exe(p) == Path(f"{roaming}/BFME Competetive Arena/BfmeFoundationProject_OnlineArena.exe")
    assert AOTR.exe(p) == Path("/b/prefix/drive_c/AgeoftheRing/AotR_Launcher.exe")
    assert program("workshop").exe(p) == Path("/b/prefix/drive_c/BFME Tools/Workshop Studio/WorkshopStudio.exe")
    assert program("mission-control").exe(p) == Path("/b/prefix/drive_c/BFME Tools/Mission Control/MissionControl.exe")


def test_custom_storage_moves_prefix_and_downloads_but_keeps_config_and_logs(tmp_path):
    base = tmp_path / "base"
    ext = tmp_path / "external" / "My Drive"
    base.mkdir()
    ext.mkdir(parents=True)
    (base / "config.env").write_text(f"BFME_STORAGE_DIR={ext}\n", encoding="utf-8")

    p = Paths.of({"BFME_HOME": str(base)})

    assert p.base == base
    assert p.storage == ext
    assert p.has_custom_storage is True
    assert p.storage_available is True
    assert p.config == base / "config.env"
    assert p.logs == base / "logs"
    assert p.downloads == ext / "downloads"
    assert p.prefix == ext / "prefix"
    assert p.drive_c == ext / "prefix/drive_c"


def test_missing_custom_storage_is_marked_unavailable(tmp_path):
    base = tmp_path / "base"
    missing = tmp_path / "unplugged"
    base.mkdir()
    (base / "config.env").write_text(f"BFME_STORAGE_DIR={missing}\n", encoding="utf-8")

    p = Paths.of({"BFME_HOME": str(base)})

    assert p.has_custom_storage is True
    assert p.storage_available is False


def test_storage_equal_to_base_counts_as_default(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.env").write_text(f"BFME_STORAGE_DIR={base}\n", encoding="utf-8")

    p = Paths.of({"BFME_HOME": str(base)})

    assert p.has_custom_storage is False
    assert p.storage == base


def test_unmounted_empty_mount_point_is_detected_as_unavailable_after_marking(tmp_path):
    base = tmp_path / "base"
    mount = tmp_path / "mnt-drive"
    base.mkdir()
    mount.mkdir()
    (base / "config.env").write_text(f"BFME_STORAGE_DIR={mount}\n", encoding="utf-8")

    p = Paths.of({"BFME_HOME": str(base)})
    p.mark_storage()
    assert p.storage_available is True

    # Simulate unmounting an fstab drive: the empty mount-point folder stays, but the marker disappears.
    (mount / ".bfme-storage").unlink()
    assert Paths.of({"BFME_HOME": str(base)}).storage_available is False


def test_unreadable_config_does_not_crash_paths_of(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    (base / "config.env").write_bytes(b"\xff\xfe\xfd")

    p = Paths.of({"BFME_HOME": str(base)})

    assert p.has_custom_storage is False
    assert p.storage == base
