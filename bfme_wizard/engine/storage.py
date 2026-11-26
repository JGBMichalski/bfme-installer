"""Validating and inspecting a custom folder for the game environment and downloads.

Proton's Wine prefix needs a writable Linux filesystem (symlinks, colons in file names such as `dosdevices/c:`, and Unix
ownership). External drives formatted as NTFS, exFAT or FAT32, and folders exposed only through Flatpak's FUSE document
portal, cannot host it reliably.
"""

from __future__ import annotations

import os
import re
import secrets
import shlex
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

RELEASE_APP_ID = "com.jgbmichalski.BfmeInstaller"
MOUNTINFO = Path("/proc/self/mountinfo")
STORAGE_MARKER = ".bfme-storage"
OCTAL_ESCAPE = re.compile(r"\\([0-7]{3})")

# Filesystems that cannot reliably hold a Proton Wine prefix (missing symlinks, forbidden colons, or missing POSIX
# ownership), mapped to player-facing names.
UNSUPPORTED_FS: dict[str, str] = {
    "ntfs": "NTFS",
    "ntfs3": "NTFS",
    "fuseblk": "Windows (NTFS/exFAT)",
    "exfat": "exFAT",
    "vfat": "FAT32",
    "msdos": "FAT",
    "cifs": "network (SMB)",
    "smb3": "network (SMB)",
    "fuse.sshfs": "network (SSHFS)",
}
PORTAL_FS = frozenset({"portal", "fuse.portal"})


@dataclass(frozen=True)
class StorageProblem:
    """Why a folder cannot be used for the game environment, and an optional command that fixes it."""

    kind: str  # invalid | portal | missing | filesystem | unwritable
    message: str
    fix: str | None = None


def _unescape_mount(raw: str) -> str:
    """Decode mountinfo octal escapes such as \\040 (space), \\011 (tab), \\012 (newline), \\134 (backslash)."""
    return OCTAL_ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), raw)


def _resolve(path: Path) -> Path:
    """Resolve symlinks and relative segments, falling back to `path` on OS errors."""
    try:
        return path.resolve()
    except OSError:
        return path


def same_folder(a: Path, b: Path) -> bool:
    """Whether two paths refer to the same folder, resolving symlinks when possible."""
    return _resolve(a) == _resolve(b)


def mount_info(path: Path, mountinfo: Path | None = None) -> tuple[str, str] | None:
    """(mount_point, fs_type) of the filesystem holding `path`, from `/proc/self/mountinfo`. None when unreadable."""
    source = MOUNTINFO if mountinfo is None else mountinfo
    real = os.path.realpath(path)

    try:
        lines = source.read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    except OSError:
        return None

    best: tuple[str, str] | None = None

    for line in lines:
        left, sep, right = line.partition(" - ")

        if not sep:
            continue

        left_fields = left.split(" ")
        right_fields = right.split(" ")

        if len(left_fields) < 5 or not right_fields:
            continue

        mount_point = _unescape_mount(left_fields[4])
        kind = right_fields[0]
        matches = mount_point == "/" or real == mount_point or real.startswith(mount_point + "/")

        if matches and (best is None or len(mount_point) >= len(best[0])):
            best = (mount_point, kind)

    return best


def fs_type(path: Path, mountinfo: Path | None = None) -> str | None:
    """The filesystem type holding `path` (such as 'ext4' or 'btrfs'), or None when unknown."""
    info = mount_info(path, mountinfo)
    return info[1] if info is not None else None


def is_portal_path(path: Path, mountinfo: Path | None = None) -> bool:
    """Whether `path` is exposed through Flatpak's FUSE document portal (`/run/user/<uid>/doc/...`)."""
    parts = path.parts

    if len(parts) >= 5 and parts[0] == "/" and parts[1] == "run" and parts[2] == "user" and parts[4] == "doc":
        return True

    info = mount_info(path, mountinfo)
    return info is not None and info[1].lower() in PORTAL_FS


def portal_host_path(path: Path) -> str | None:
    """The real host path behind a Flatpak document-portal path, if the portal exposes it via xattr."""
    try:
        raw = os.getxattr(path, "user.document-portal.host-path")
    except (AttributeError, OSError):
        return None

    text = raw.rstrip(b"\x00").decode("utf-8", errors="replace").strip()
    return text or None


def portal_fix_command(host_path: str | None, environ: dict[str, str] | None = None) -> str | None:
    """The `flatpak override` command that grants direct access to a folder outside the built-in external mount points.
    Returns None when the path contains a colon (which Flatpak parses as a permission suffix)."""
    if host_path and ":" in host_path:
        return None

    env = os.environ if environ is None else environ
    app_id = env.get("FLATPAK_ID") or RELEASE_APP_ID
    target = shlex.quote(host_path) if host_path else "'/path/to/folder'"
    return f"flatpak override --user --filesystem={target} {app_id}"


def free_gb(path: Path, *, must_exist: bool = True) -> int | None:
    """Whole gigabytes free on the filesystem holding `path`, or None when unavailable."""
    target = path

    if not must_exist:
        while not target.is_dir() and target != target.parent:
            target = target.parent
    elif not target.is_dir():
        return None

    try:
        return shutil.disk_usage(target).free // (1024**3)
    except OSError:
        return None


def _probe_folder(path: Path) -> StorageProblem | None:
    """Check that `path` is writable and supports symlinks with colons (as Wine's `dosdevices/c:` requires)."""
    token = f"{os.getpid()}-{secrets.token_hex(4)}"
    write_probe = path / f".bfme-write-probe-{token}"

    try:
        write_probe.write_text("", encoding="utf-8")
    except OSError:
        return StorageProblem("unwritable", f"Cannot write to '{path}'. Check the folder's permissions.")
    finally:
        try:
            write_probe.unlink(missing_ok=True)
        except OSError:
            pass

    link_probe = path / f".bfme-link-probe-{token}:"

    try:
        os.symlink(".", link_probe)
    except OSError:
        return StorageProblem(
            "filesystem",
            f"'{path}' does not support the symlinks and file names Proton needs (it may be NTFS, exFAT or FAT32). "
            "Use a drive formatted with a Linux filesystem such as ext4 or btrfs.",
        )
    finally:
        try:
            link_probe.unlink(missing_ok=True)
        except OSError:
            pass

    return None


def _looks_like_prefix(path: Path) -> bool:
    """Whether `path` itself looks like the inside of a game environment (a `prefix/` folder)."""
    return (path / "drive_c").is_dir() or (path / "system.reg").is_file()


def validate_storage(
    path: Path,
    *,
    environ: dict[str, str] | None = None,
    mountinfo: Path | None = None,
    probe: bool = True,
    disallow_inside: Iterable[Path] = (),
) -> StorageProblem | None:
    """Return a StorageProblem if `path` cannot hold the game environment, else None."""
    raw = str(path)

    if "\n" in raw or "\r" in raw or not path.is_absolute():
        return StorageProblem("invalid", f"'{path}' cannot be used as the game environment folder.")

    resolved = _resolve(path)

    if resolved == Path("/"):
        return StorageProblem("invalid", f"'{path}' cannot be used as the game environment folder.")

    for root in disallow_inside:
        resolved_root = _resolve(root)

        if resolved == resolved_root or resolved_root in resolved.parents:
            return StorageProblem("invalid", f"Choose a folder outside '{root}'.")

    if is_portal_path(path, mountinfo):
        host = portal_host_path(path)
        fix = portal_fix_command(host, environ)

        if host and ":" in host:
            return StorageProblem(
                "portal",
                "BFME Installer does not have direct access to that folder, and Flatpak cannot grant access to a "
                "folder whose path contains a colon (:). Choose another folder.",
            )

        return StorageProblem(
            "portal",
            "BFME Installer does not have direct access to that folder. Give it access with the command below, "
            "restart BFME Installer, and choose the folder again.",
            fix=fix,
        )

    if not path.is_dir():
        return StorageProblem(
            "missing",
            f"The folder '{path}' is not connected. If it is on an external drive, connect the drive and try again.",
        )

    if _looks_like_prefix(path):
        return StorageProblem(
            "invalid",
            f"'{path}' is already the inside of a game environment. Choose its parent folder '{path.parent}' instead.",
        )

    kind = fs_type(path, mountinfo)

    if kind is not None and kind.lower() in UNSUPPORTED_FS:
        label = UNSUPPORTED_FS[kind.lower()]
        return StorageProblem(
            "filesystem",
            f"'{path}' is on a {label} filesystem, which Proton cannot use for a game environment. "
            "Use a drive formatted with a Linux filesystem such as ext4 or btrfs.",
        )

    if probe:
        return _probe_folder(path)

    return None
