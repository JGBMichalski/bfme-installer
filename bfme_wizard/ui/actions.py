"""What the pages ask the window to do: tell the player something, copy, open a file or folder, ask before deleting,
and start the controller's work with a toast for how it went."""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from ..control.model import SetupModel
from ..engine.paths import Paths
from ..engine.programs import program
from ..engine.storage import same_folder, validate_storage
from ..services.diagnostics import Diagnostics
from .dialogs import confirm, show_storage_error

if TYPE_CHECKING:
    from .window import WizardWindow

CLOSE_FIRST = "Close the AIO Launcher, the Arena and Age of the Ring first."


class WindowActions:
    def __init__(self, window: WizardWindow) -> None:
        self.window = window
        self.controller = window.controller
        self._copying_diagnostics = False
        self._destroyed = False
        self.window.connect("destroy", self._on_window_destroy)

    def _on_window_destroy(self, *_args) -> None:
        self._destroyed = True

    # Telling the player

    def toast(self, text: str) -> Adw.Toast:
        toast = Adw.Toast.new(text)
        self.window.toasts.add_toast(toast)
        return toast

    def copy(self, text: str, toast: str) -> None:
        self.window.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(GObject.Value(str, text)))
        self.toast(toast)

    def not_now(self) -> None:
        """The controller refused: say why."""
        self.toast(self.controller.blocked_reason() or "Not now.")

    def quit(self) -> None:
        self.window.get_application().quit()

    # Files and folders

    def copy_diagnostics(self) -> None:
        if self._copying_diagnostics:
            return

        self._copying_diagnostics = True
        paths = Paths.of()
        version = self.window.updater.local or "dev"
        snapshot = SetupModel()
        snapshot.status = self.controller.model.status
        snapshot.checks = dict(self.controller.model.checks)
        snapshot.fixes = dict(self.controller.model.fixes)

        def finish(report: str | None, failed: bool) -> bool:
            self._copying_diagnostics = False
            if self._destroyed:
                return False
            if failed or report is None:
                self.toast("Could not build diagnostics report.")
            else:
                self.copy(report, "Diagnostics copied (home folder redacted). Check it before you share it.")
            return False

        def work() -> None:
            try:
                report = Diagnostics(paths.logs, paths=paths).report(version, snapshot)
            except Exception:
                GLib.idle_add(finish, None, True)
                return
            GLib.idle_add(finish, report, False)

        threading.Thread(target=work, daemon=True).start()

    def open_logs(self) -> None:
        logs = Paths.of().logs
        target = Diagnostics(logs).any_log()

        if target is None:
            self.toast("There are no logs yet.")
            return

        def opened(launcher: Gtk.FileLauncher, result: Gio.AsyncResult) -> None:
            try:
                launcher.open_containing_folder_finish(result)
            except GLib.Error:
                self.toast(f"Could not open it. The logs are in {logs}")

        Gtk.FileLauncher.new(Gio.File.new_for_path(str(target))).open_containing_folder(self.window, None, opened)

    def open_config(self) -> None:
        config = Paths.of().config

        if not config.is_file():
            self.toast("There is no settings file yet. The first setup creates it.")
            return

        self._open(config, "file")

    def open_folder(self, folder: Path) -> None:
        self._open(folder, "folder")

    def _open(self, path: Path, what: str) -> None:
        """Open a file or folder with the player's program for it. When that fails, say where it is."""

        def opened(launcher: Gtk.FileLauncher, result: Gio.AsyncResult) -> None:
            try:
                launcher.launch_finish(result)
            except GLib.Error:
                toast = self.toast(f"Could not open it. The {what} is {path}")
                toast.set_button_label("Copy path")
                toast.connect("button-clicked", lambda *_: self.copy(str(path), "Path copied"))

        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self.window, None, opened)

    # The controller's work

    def install_program(self, key: str) -> None:
        """Install from the Programs page. The setup shows on the main page, so leave this one first."""
        if program(key).accepts_local_file:
            self.controller.set_aotr_zip(None)
        self.window.nav.pop_to_page(self.window.root_page)
        self.controller.install([program(key).job])

    def install_program_from_file(self, key: str) -> None:
        """Install from the Programs page using a local zip file the player already has."""

        def start(path: Path) -> None:
            self.window.nav.pop_to_page(self.window.root_page)
            self.controller.set_aotr_zip(path)
            self.controller.install([program(key).job])

        self.choose_aotr_zip(start)

    def pick_aotr_zip(self) -> None:
        """Let the player pick an existing Age of the Ring zip file on the start page."""
        self.choose_aotr_zip(self.controller.set_aotr_zip)

    def clear_aotr_zip(self) -> None:
        """Switch back to downloading Age of the Ring from ModDB."""
        self.controller.set_aotr_zip(None)

    def retry_aotr_with_file(self) -> None:
        """Retry a failed Age of the Ring step using a local zip file the player already has."""
        self.choose_aotr_zip(self.controller.retry_with_aotr_zip)

    def choose_aotr_zip(self, on_picked: Callable[[Path], None]) -> None:
        """Open a file chooser for an existing Age of the Ring zip file."""
        if self.controller.checking:
            self.not_now()
            return

        zip_filter = Gtk.FileFilter()
        zip_filter.set_name("Zip archives")
        zip_filter.add_suffix("zip")
        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(zip_filter)
        filters.append(all_filter)

        dialog = Gtk.FileDialog(
            title="Choose Age of the Ring zip file",
            filters=filters,
            default_filter=zip_filter,
        )
        dialog.open(self.window, None, self._on_aotr_zip_picked, on_picked)

    def _on_aotr_zip_picked(
        self,
        source: Gtk.FileDialog,
        result: Gio.AsyncResult,
        on_picked: Callable[[Path], None],
    ) -> None:
        """Handle the zip file chosen in the file dialog."""
        try:
            chosen = source.open_finish(result)
        except GLib.Error:
            return

        raw = chosen.get_path() if chosen is not None else None

        if not raw:
            self.toast("Choose a local zip file on your computer.")
            return

        on_picked(Path(raw))

    def confirm_remove(self, key: str) -> None:
        info = program(key)
        confirm(
            self.window,
            f"Remove {info.name}?",
            f"{info.removal}\n\nYou can install it again from the Programs page.\n\n{CLOSE_FIRST}",
            "Remove",
            lambda: self.remove(key),
        )

    def remove(self, key: str) -> None:
        name = program(key).name

        def done(ok: bool) -> None:
            if ok:
                self.toast(f"{name[:1].upper()}{name[1:]} was removed.")
                return

            error = self.controller.model.error  # still there: the setup is looked at again right after this

            if error:
                self.toast(f"Could not remove {name}: {error.message}")
            else:
                self.toast(f"Could not remove {name}.")

        if not self.controller.remove(key, done):
            self.not_now()

    def confirm_stop_programs(self) -> None:
        """Ask before ending the Wine session and closing every open program and game."""
        confirm(
            self.window,
            "Stop running programs?",
            "This ends the Wine session and closes every open BFME program and game in the game environment. "
            "Unsaved progress in running games may be lost.",
            "Stop all",
            self.stop_running_programs,
        )

    def stop_running_programs(self) -> None:
        """End the Wine session so hung programs and games close."""

        def done(ok: bool) -> None:
            if ok:
                self.toast("Stopped all running programs.")
            else:
                self.toast(
                    self.controller.last_stop_error
                    or "Could not stop running programs. Open the logs folder from Settings."
                )

        if not self.controller.stop_running_programs(done):
            self.toast(self.controller.stop_blocked_reason() or "Not now.")

    def confirm_repair(self) -> None:
        confirm(
            self.window,
            "Repair the game environment?",
            "This checks Proton, reapplies registry settings, restores the Arena overlay, clears the shader cache "
            "and refreshes menu shortcuts. Your installed games, Age of the Ring and saves are not deleted."
            f"\n\n{CLOSE_FIRST}",
            "Repair",
            self.repair,
            destructive=False,
        )

    def repair(self) -> None:
        def done(ok: bool) -> None:
            if ok:
                self.toast("The game environment was repaired.")
                return

            error = self.controller.model.error

            if error:
                self.toast(f"The repair failed: {error.message}")
            else:
                self.toast("The repair failed. Open the logs folder from Settings.")

        if self.controller.repair(done):
            self.window.nav.pop_to_page(self.window.root_page)
        else:
            self.not_now()

    def confirm_reset(self) -> None:
        confirm(
            self.window,
            "Delete the game environment?",
            "This deletes the game environment, including every game you installed and Age of the Ring. "
            f"This cannot be undone.\n\n{CLOSE_FIRST}",
            "Delete and set up again",
            self.reset,
        )

    def reset(self) -> None:
        def done(ok: bool) -> None:
            if ok:
                self.toast("The game environment was deleted.")
            else:
                self.toast("The reset failed. Open the logs folder from Settings.")

        if self.controller.reset(done):
            self.window.nav.pop_to_page(self.window.root_page)
        else:
            self.not_now()

    def change_graphics(self, backend: str) -> None:
        """Switch the graphics backend. The page shows the new one once the setup has saved it."""
        name = "OpenGL" if backend == "opengl" else "Vulkan"

        def done(ok: bool) -> None:
            if ok:
                self.toast(f"Now using {name}. It takes effect the next time you open a program.")
            else:
                self.toast(f"Could not switch to {name}. Open the logs folder from Settings.")

        if not self.controller.set_graphics(backend, done):
            self.not_now()

    def change_option(self, option: str, value: str | int) -> None:
        """Save one of the other graphics settings. The page shows it once the setup has saved it."""

        def done(ok: bool) -> None:
            if ok:
                self.toast("Saved. It takes effect the next time you open a program.")
            else:
                self.toast("Could not save the setting. Open the logs folder from Settings.")

        if not self.controller.set_option(option, value, done):
            self.not_now()

            # Put the row back to what is saved.
            if self.window.settings is not None:
                self.window.settings.refresh(force=True)

    def choose_storage(self) -> None:
        """Let the player pick a folder for the game environment and downloads."""
        if self.controller.blocked_reason() is not None:
            self.not_now()
            return

        dialog = Gtk.FileDialog(title="Choose game environment folder")
        current = Paths.of()

        if current.has_custom_storage and current.storage_available:
            dialog.set_initial_folder(Gio.File.new_for_path(str(current.storage)))

        dialog.select_folder(self.window, None, self._on_storage_picked)

    def _on_storage_picked(self, source: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        """Handle the folder chosen in the file dialog."""
        try:
            folder = source.select_folder_finish(result)
        except GLib.Error:
            return

        raw = folder.get_path() if folder is not None else None

        if not raw:
            self.toast("Choose a local folder on your computer or an external drive.")
            return

        self.change_storage(Path(raw))

    def reset_storage(self) -> None:
        """Switch back to the app's default folder for the game environment."""
        self.change_storage(None)

    def change_storage(self, path: Path | None) -> None:
        """Save a custom storage folder (or None for the default), validating first and confirming if switching away
        from an existing or disconnected game environment."""
        if self.controller.blocked_reason() is not None:
            self.not_now()
            return

        known = self.controller.model.known
        current = Paths.of()
        target_path: Path | None

        if path is None or same_folder(path, current.base):
            if not known.storage_path:
                return

            target_path = None
        else:
            if known.storage_path and same_folder(path, Path(known.storage_path)):
                return

            problem = validate_storage(path, probe=False, disallow_inside=(current.base, current.prefix))

            if problem is not None:
                show_storage_error(
                    self.window,
                    problem.message,
                    fix=problem.fix,
                    on_copy=lambda cmd: self.copy(cmd, "Command copied"),
                )
                return

            target_path = path

        disconnected = bool(known.storage_path) and not known.storage_available

        if self.controller.model.environment_ready or disconnected:
            target_label = "the default folder" if target_path is None else str(target_path)

            if disconnected:
                consequence = (
                    "Existing files will not be moved or deleted, and shortcuts for programs on the disconnected "
                    "drive will be removed until you switch back."
                )
            else:
                consequence = (
                    "Your existing files and games will not be moved or deleted, and shortcuts for programs at the "
                    "old location will be removed until you switch back."
                )

            confirm(
                self.window,
                "Change game environment location?",
                f"BFME Installer will use {target_label} instead.\n\n{consequence}",
                "Change location",
                lambda: self._apply_storage(target_path),
                destructive=False,
            )
            return

        self._apply_storage(target_path)

    def _apply_storage(self, path: Path | None) -> None:
        """Start saving the chosen storage folder through the controller."""
        if not self.controller.set_storage(path, partial(self._on_storage_applied, path)):
            self.not_now()

    def _on_storage_applied(self, path: Path | None, ok: bool, error: str | None, fix: str | None) -> None:
        """Show a toast on success or explain why the chosen folder could not be used."""
        if ok:
            self.toast("Using the default location." if path is None else "Game environment location saved.")
            return

        show_storage_error(
            self.window,
            error or "Could not use that folder.",
            fix=fix,
            on_copy=lambda cmd: self.copy(cmd, "Command copied"),
        )
