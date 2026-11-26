"""engine.storage: validating custom folders for the game environment and downloads."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from bfme_wizard.engine import storage


def write_mountinfo(tmp_path, *entries):
    """Create a fake /proc/self/mountinfo with (mount_point, fs_type) pairs."""
    lines = []

    for index, (mount_point, fs_type) in enumerate(entries, 1):
        escaped = mount_point.replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011").replace("\n", "\\012")
        lines.append(f"{index} 0 0:{index} / {escaped} rw - {fs_type} /dev/test rw")

    path = tmp_path / "mountinfo"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_mount_info_picks_the_longest_matching_mount_and_unescapes_octal_escapes(tmp_path):
    drive = tmp_path / "My External\tDrive" / "BFME"
    drive.mkdir(parents=True)
    mountinfo = write_mountinfo(
        tmp_path,
        ("/", "ext4"),
        (str(tmp_path), "btrfs"),
        (str(tmp_path / "My External\tDrive"), "ntfs3"),
    )

    assert storage.mount_info(drive, mountinfo) == (str(tmp_path / "My External\tDrive"), "ntfs3")
    assert storage.fs_type(drive, mountinfo) == "ntfs3"


def test_mount_info_prefers_later_stacked_mount(tmp_path):
    drive = tmp_path / "mount"
    drive.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"), (str(drive), "ext4"), (str(drive), "ntfs3"))

    assert storage.fs_type(drive, mountinfo) == "ntfs3"


def test_mount_info_returns_none_when_file_cannot_be_read(tmp_path):
    assert storage.mount_info(tmp_path, tmp_path / "missing-mountinfo") is None


def test_is_portal_path_detects_document_portal_paths_and_mounts(tmp_path):
    normal = tmp_path / "drive"
    normal.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))

    assert not storage.is_portal_path(normal, mountinfo)
    assert storage.is_portal_path(Path("/run/user/1000/doc/abc123/BFME"), mountinfo)

    portal_mount = write_mountinfo(tmp_path, ("/", "ext4"), (str(normal), "portal"))
    assert storage.is_portal_path(normal, portal_mount)


def test_portal_host_path_reads_and_cleans_xattr(monkeypatch):
    monkeypatch.setattr(storage.os, "getxattr", lambda _p, _k: b"/games/BFME\x00")
    assert storage.portal_host_path(Path("/run/user/1000/doc/x/BFME")) == "/games/BFME"

    monkeypatch.setattr(storage.os, "getxattr", lambda _p, _k: (_ for _ in ()).throw(OSError("no xattr")))
    assert storage.portal_host_path(Path("/run/user/1000/doc/x/BFME")) is None


def test_portal_fix_command_uses_flatpak_id_quotes_spaces_and_handles_colons():
    assert (
        storage.portal_fix_command("/data/My Games", {"FLATPAK_ID": "com.example.App"})
        == "flatpak override --user --filesystem='/data/My Games' com.example.App"
    )
    assert (
        storage.portal_fix_command(None, {})
        == "flatpak override --user --filesystem='/path/to/folder' com.jgbmichalski.BfmeInstaller"
    )
    assert storage.portal_fix_command("/data/games:1", {}) is None


def test_validate_storage_accepts_a_writable_linux_folder(tmp_path):
    folder = tmp_path / "bfme"
    folder.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))

    assert storage.validate_storage(folder, mountinfo=mountinfo) is None
    # Probes are cleaned up afterwards.
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("bad", [Path("relative/path"), Path("/"), Path("/tmp/a\nb")])
def test_validate_storage_rejects_relative_root_and_newline_paths(bad):
    problem = storage.validate_storage(bad)
    assert problem is not None and problem.kind == "invalid"


def test_validate_storage_rejects_folders_inside_disallowed_roots_even_via_symlink(tmp_path):
    prefix = tmp_path / "prefix"
    inside = prefix / "drive_c" / "games"
    inside.mkdir(parents=True)
    link = tmp_path / "shortcut-to-games"
    link.symlink_to(inside)

    for candidate in (inside, link):
        problem = storage.validate_storage(candidate, disallow_inside=(prefix,))
        assert problem is not None and problem.kind == "invalid"


def test_validate_storage_rejects_picking_a_prefix_folder_itself(tmp_path):
    parent = tmp_path / "BFME"
    prefix = parent / "prefix"
    (prefix / "drive_c").mkdir(parents=True)
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))

    problem = storage.validate_storage(prefix, mountinfo=mountinfo)

    assert problem is not None
    assert problem.kind == "invalid"
    assert str(parent) in problem.message


def test_validate_storage_rejects_portal_paths_with_an_override_fix(monkeypatch):
    monkeypatch.setattr(storage, "portal_host_path", lambda _p: "/home/alice/My Games")

    problem = storage.validate_storage(Path("/run/user/1000/doc/deadbeef/My Games"), environ={})

    assert problem is not None
    assert problem.kind == "portal"
    assert problem.fix == "flatpak override --user --filesystem='/home/alice/My Games' com.jgbmichalski.BfmeInstaller"


def test_validate_storage_rejects_portal_path_with_colon_without_broken_command(monkeypatch):
    monkeypatch.setattr(storage, "portal_host_path", lambda _p: "/home/alice/Games:2")

    problem = storage.validate_storage(Path("/run/user/1000/doc/deadbeef/Games:2"), environ={})

    assert problem is not None
    assert problem.kind == "portal"
    assert problem.fix is None
    assert "colon" in problem.message


def test_validate_storage_reports_a_missing_folder(tmp_path):
    missing = tmp_path / "disconnected-drive"
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))

    problem = storage.validate_storage(missing, mountinfo=mountinfo)

    assert problem is not None
    assert problem.kind == "missing"
    assert "not connected" in problem.message


@pytest.mark.parametrize(
    "fs, label",
    [
        ("ntfs", "NTFS"),
        ("ntfs3", "NTFS"),
        ("fuseblk", "Windows (NTFS/exFAT)"),
        ("exfat", "exFAT"),
        ("vfat", "FAT32"),
    ],
)
def test_validate_storage_rejects_non_linux_filesystems_with_readable_names(tmp_path, fs, label):
    drive = tmp_path / "usb"
    drive.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"), (str(drive), fs))

    problem = storage.validate_storage(drive, mountinfo=mountinfo)

    assert problem is not None
    assert problem.kind == "filesystem"
    assert label in problem.message
    assert "ext4 or btrfs" in problem.message


def test_validate_storage_rejects_when_symlink_with_colon_fails(tmp_path, monkeypatch):
    drive = tmp_path / "usb"
    drive.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))
    monkeypatch.setattr(storage.os, "symlink", lambda *_a: (_ for _ in ()).throw(OSError("Operation not permitted")))

    problem = storage.validate_storage(drive, mountinfo=mountinfo)

    assert problem is not None
    assert problem.kind == "filesystem"


def test_validate_storage_rejects_an_unwritable_folder(tmp_path, monkeypatch):
    drive = tmp_path / "ro"
    drive.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))
    monkeypatch.setattr(Path, "write_text", lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("read-only")))

    problem = storage.validate_storage(drive, mountinfo=mountinfo)

    assert problem is not None
    assert problem.kind == "unwritable"


def test_concurrent_probes_in_the_same_folder_do_not_collide(tmp_path):
    drive = tmp_path / "drive"
    drive.mkdir()
    mountinfo = write_mountinfo(tmp_path, ("/", "ext4"))

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: storage.validate_storage(drive, mountinfo=mountinfo), range(32)))

    assert results == [None] * 32
    assert list(drive.iterdir()) == []


def test_free_gb_respects_must_exist(tmp_path):
    missing = tmp_path / "not-created-yet"

    assert storage.free_gb(tmp_path) is not None
    assert storage.free_gb(missing, must_exist=True) is None
    assert storage.free_gb(missing, must_exist=False) is not None
