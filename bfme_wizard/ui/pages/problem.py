"""The page for a setup that cannot go on: the system needs a change (with the commands to run), or a step failed."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ...control.controller import Controller
from ...control.steps import STEPS
from ..widgets import clear, first_icon, pill

if TYPE_CHECKING:
    from ..actions import WindowActions


class ProblemPage:
    def __init__(self, controller: Controller, actions: WindowActions) -> None:
        self.controller = controller
        self.actions = actions
        self.view = Adw.StatusPage()
        clamp = Adw.Clamp(maximum_size=520)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        clamp.set_child(self.box)
        self.view.set_child(clamp)

    def refresh(self) -> None:
        clear(self.box)

        if self.controller.model.state == "blocked":
            self._blocked()
        elif self.controller.model.state == "unavailable":
            self._unavailable()
        else:
            self._failed()

    def _unavailable(self) -> None:
        """Render the page shown when a custom storage drive is disconnected."""
        m = self.controller.model
        path = GLib.markup_escape_text(m.known.storage_path or "the configured folder")
        self.view.set_icon_name(first_icon("drive-harddisk-symbolic", "folder-symbolic", "dialog-warning-symbolic"))
        self.view.set_title("Game environment not connected")
        self.view.set_description(
            f"The folder {path} is not connected.\n\n"
            "If it is on an external drive, connect the drive and press Try again."
        )
        self.box.append(pill("Try again", self.controller.start))
        others = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        others.append(pill("Change location", self.actions.choose_storage, suggested=False))
        others.append(pill("Use default", self.actions.reset_storage, suggested=False))
        self.box.append(others)

    def _blocked(self) -> None:
        """Render the page shown when one or more required system checks failed."""
        m = self.controller.model
        failed_ids = {cid for cid, check in m.checks.items() if check.level == "fail"}
        storage_failed = "storage" in failed_ids
        only_storage = failed_ids == {"storage"}

        self.view.set_icon_name(first_icon("dialog-warning-symbolic", "dialog-error-symbolic"))
        self.view.set_title(
            "Game environment location cannot be used" if only_storage else "Your system needs a change"
        )

        if only_storage and "storage" in m.fixes:
            description = (
                "This app does not have direct access to that folder. "
                "Run the command below in a terminal, or choose another folder."
            )
        elif only_storage:
            description = (
                "The chosen game environment folder cannot be used. Connect the drive, or choose another folder."
            )
        else:
            description = (
                "Only your system can install these, and this app is not allowed to. "
                "Run each command in a terminal, then press Recheck."
            )

        self.view.set_description(description)
        problems = m.problems

        if problems:
            group = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])

            for problem in problems:
                group.append(self._row(problem.message, problem.command))

            self.box.append(group)
        elif m.error:
            self.box.append(Gtk.Label(label=m.error.message, wrap=True))

        # A running Flatpak mounts extensions and filesystem overrides at launch only. A fresh start is needed.
        needs_restart = bool(os.environ.get("FLATPAK_ID")) and (
            "flatpak-32bit" in failed_ids or (storage_failed and "storage" in m.fixes)
        )

        if needs_restart:
            self.box.append(
                Gtk.Label(
                    label="After the command finishes, close this window and open BFME Installer again.", wrap=True
                )
            )
            self.box.append(pill("Close", self.actions.quit))
        else:
            self.box.append(pill("Recheck", self.controller.recheck))

        if storage_failed:
            others = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
            others.append(pill("Change location", self.actions.choose_storage, suggested=False))
            others.append(pill("Use default", self.actions.reset_storage, suggested=False))
            self.box.append(others)

    def _failed(self) -> None:
        m = self.controller.model
        step = "the setup"

        if m.failed_step:
            step = STEPS.title_of(m.failed_step)

        message = "The setup stopped unexpectedly."

        if m.error:
            message = m.error.message

        aotr_file_step = m.failed_step in ("aotr-download", "aotr-unpack")
        using_local_file = aotr_file_step and m.aotr_zip is not None

        self.view.set_icon_name(first_icon("dialog-error-symbolic", "dialog-warning-symbolic"))
        self.view.set_title("Something went wrong")
        self.view.set_description(
            f"{GLib.markup_escape_text(step)}: {GLib.markup_escape_text(message)}\n\n"
            "Nothing was lost. You can try this step again."
        )

        if aotr_file_step:
            primary = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
            primary.append(pill("Retry", self.controller.retry))
            choose_label = "Choose another file..." if using_local_file else "Use existing file..."
            primary.append(pill(choose_label, self.actions.retry_aotr_with_file, suggested=False))
            self.box.append(primary)
        else:
            self.box.append(pill("Retry", self.controller.retry))

        # One row: four stacked buttons do not fit.
        leave = "Back to start"

        if m.has_home_screen:
            leave = "Back to home"

        others = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)

        if using_local_file:
            others.append(pill("Download instead", lambda: self.controller.retry_with_aotr_zip(None), suggested=False))

        others.append(pill(leave, self.controller.back_home, suggested=False))
        others.append(pill("Copy log", lambda: self.actions.copy(m.log_text(), "Log copied"), suggested=False))
        self.box.append(others)

    def _row(self, message: str, command: str | None) -> Adw.ActionRow:
        row = Adw.ActionRow(title=GLib.markup_escape_text(message))

        if command:
            row.set_subtitle(GLib.markup_escape_text(command))
            row.set_subtitle_selectable(True)
            row.add_css_class("monospace")
            button = Gtk.Button(
                icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Copy the command"
            )
            button.add_css_class("flat")
            button.connect("clicked", lambda *_: self.actions.copy(command, "Command copied"))
            row.add_suffix(button)

        return row
