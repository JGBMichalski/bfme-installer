"""The start page, where the player chooses programs. It returns after a stop, with a Resume button."""

from __future__ import annotations

from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ...control.controller import Controller
from ...engine.programs import PROGRAMS
from ..widgets import first_icon, pill, storage_subtitle

if TYPE_CHECKING:
    from ..actions import WindowActions

FRESH = ("Set up BFME on Linux", "Choose what to install.")
READY = ("Choose what to install", "Your game environment is ready.")
PAUSED = ("Setup paused", "Resume where you left off, or change what to install.")


class StartPage:
    def __init__(self, controller: Controller, actions: WindowActions | None = None) -> None:
        self.controller = controller
        self.actions = actions
        self.view = Adw.StatusPage(
            css_classes=["compact"],
            icon_name=first_icon(
                "system-software-install-symbolic", "folder-download-symbolic", "emblem-system-symbolic"
            ),
        )
        group = Adw.PreferencesGroup()
        self._checks: dict[str, Gtk.CheckButton] = {}
        # The programs offered here, in install order. The Arena is not one: it comes with the AIO Launcher.
        for program in PROGRAMS:
            if program.choice is None:
                continue

            title, subtitle = program.choice
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER, css_classes=["selection-mode"])
            check.connect("toggled", lambda *_: self.refresh())
            row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(subtitle), activatable_widget=check)
            row.add_prefix(check)
            group.add(row)
            self._checks[program.key] = check

        self.location_group = Adw.PreferencesGroup()
        self.location_row = Adw.ActionRow(title="Game environment location", subtitle="Default")
        self.reset_location_button = Gtk.Button(
            icon_name="edit-undo-symbolic",
            valign=Gtk.Align.CENTER,
            css_classes=["flat"],
            tooltip_text="Use default location",
            visible=False,
        )
        self.reset_location_button.connect("clicked", lambda *_: self._reset_location())
        self.change_location_button = Gtk.Button(
            label="Change...",
            valign=Gtk.Align.CENTER,
            css_classes=["flat"],
        )
        self.change_location_button.connect("clicked", lambda *_: self._choose_location())
        self.location_row.add_suffix(self.reset_location_button)
        self.location_row.add_suffix(self.change_location_button)
        self.location_group.add(self.location_row)

        self.button = pill("Install", self._install)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(group)
        box.append(self.location_group)
        box.append(self.button)
        clamp = Adw.Clamp(maximum_size=520)
        clamp.set_child(box)
        self.view.set_child(clamp)

    @property
    def selected(self) -> tuple[str, ...]:
        """Ticked programs, in install order."""
        return tuple(program for program, check in self._checks.items() if check.get_active())

    def enter(self) -> None:
        """Tick the remembered choice."""
        chosen = set(self.controller.model.plan.selection)
        for program, check in self._checks.items():
            check.set_active(program in chosen)
        self.refresh()

    def refresh(self) -> None:
        """Update text and buttons. Never changes the ticks."""
        m = self.controller.model
        title, description = PAUSED if m.paused else READY if m.environment_ready else FRESH
        self.view.set_title(title)
        self.view.set_description(description)
        show_location = not m.environment_ready and not m.paused
        self.location_group.set_visible(show_location)

        if show_location:
            subtitle = storage_subtitle(m.known.storage_path, m.known.storage_available)
            self.location_row.set_subtitle(GLib.markup_escape_text(subtitle))
            self.reset_location_button.set_visible(bool(m.known.storage_path))
            can_change = self.controller.blocked_reason() is None
            self.change_location_button.set_sensitive(can_change)
            self.reset_location_button.set_sensitive(can_change)
        self.button.set_label("Resume" if m.resumes(self.selected) else "Install")
        # The script ignores clicks while busy.
        self.button.set_sensitive(bool(self.selected) and not self.controller.checking)

    def _choose_location(self) -> None:
        """Open the folder picker to choose a custom game environment location."""
        if self.actions is not None:
            self.actions.choose_storage()

    def _reset_location(self) -> None:
        """Switch the game environment location back to the default folder."""
        if self.actions is not None:
            self.actions.reset_storage()

    def _install(self) -> None:
        self.controller.install(self.selected)
