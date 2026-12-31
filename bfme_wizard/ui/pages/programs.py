"""The Programs page: install a program that is missing, or remove one that is installed.

It only shows the model and asks the window to act. The window asks the player to confirm a removal, because that deletes files.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ...control.apps import LAUNCH_ERROR_FALLBACK, QUICK_EXIT_NOTE
from ...control.controller import Controller
from ...engine.programs import PROGRAMS, TOOLS, Program, program
from ..widgets import program_icon

ROW_ICON_SIZE = 40
DESCRIPTION = (
    "Install a program you skipped, or remove one you no longer use. "
    "Removing a program does not touch the games you installed with the AIO Launcher."
)


def _join(names: list[str]) -> str:
    """ "the Arena", "the AIO Launcher and the Arena", "the AIO Launcher, the Arena and Age of the Ring"."""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


class ProgramsPage:
    def __init__(
        self,
        controller: Controller,
        *,
        install: Callable[[str], None],
        remove: Callable[[str], None],
        open_app: Callable[[str], None],
        install_file: Callable[[str], None] | None = None,
    ) -> None:
        self.controller = controller
        self._install, self._remove, self._open = install, remove, open_app
        self._install_file = install_file
        self._items = (*PROGRAMS, *TOOLS)
        self.view = Adw.ToolbarView()
        self.view.add_top_bar(Adw.HeaderBar())
        self._key: tuple | None = None
        self._rows: list[Adw.ActionRow] = []
        self.refresh()

    def rows(self) -> list[Adw.ActionRow]:
        """The rows of the programs as they are now, one each."""
        return list(self._rows[: len(PROGRAMS)])

    def tool_rows(self) -> list[Adw.ActionRow]:
        """The rows of the tools as they are now, one each."""
        return list(self._rows[len(PROGRAMS) :])

    def refresh(self) -> None:
        """Rebuild the rows when what they show has changed, and not on every line of output: a button pressed or a dialog
        opened from a row must not be pulled away from under the player."""
        c, m = self.controller, self.controller.model
        key = (
            tuple(m.is_installed(p.key) for p in self._items),
            tuple(c.apps.state[p.key] for p in self._items),
            tuple(c.apps.errors[p.key] for p in self._items),
            tuple(c.apps.updating[p.key] for p in self._items),
            tuple(c.apps.speed[p.key] for p in self._items),
            m.state,
            m.removing,
            c.checking,
            c.blocked_reason(),
        )
        if key == self._key:
            return
        self._key = key
        running = [p for p in self._items if c.apps.state[p.key] == "running"]
        self._rows = [self._row(info, running) for info in self._items]
        programs = Adw.PreferencesGroup()
        tools = Adw.PreferencesGroup(title="Tools")
        for info, row in zip(self._items, self._rows, strict=True):
            (tools if info.is_tool else programs).add(row)
        page = Adw.PreferencesPage(description=DESCRIPTION)
        page.add(programs)
        page.add(tools)
        self.view.set_content(page)

    def _row(self, info: Program, running: list[Program]) -> Adw.ActionRow:
        c, m = self.controller, self.controller.model
        row = Adw.ActionRow(title=info.title)
        row.add_prefix(program_icon(info, ROW_ICON_SIZE))
        if m.removing == info.key:
            row.set_subtitle("Removing...")
            row.add_suffix(Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER))
            return row
        if m.is_installed(info.key):
            row.set_subtitle(GLib.markup_escape_text(self._installed_text(info, running)))
            if info.is_tool:
                opener = Gtk.Button(label="Open", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
                opener.set_sensitive(c.apps.state[info.key] != "running")
                opener.connect("clicked", lambda *_: self._open(info.key))
                row.add_suffix(opener)
            button = Gtk.Button(label="Remove", valign=Gtk.Align.CENTER, css_classes=["destructive-action"])
            # Removing ends the whole Wine session, so it also has to wait for a program that is not the one being removed.
            button.set_sensitive(c.blocked_reason() is None)
            button.connect("clicked", lambda *_: self._remove(info.key))
        else:
            row.set_subtitle(GLib.markup_escape_text(self._missing_text(info)))
            if info.accepts_local_file and self._install_file is not None:
                use_file = Gtk.Button(label="Use file...", valign=Gtk.Align.CENTER, css_classes=["flat"])
                use_file.set_sensitive(not c.checking)
                use_file.connect("clicked", lambda *_: self._install_file(info.key))
                row.add_suffix(use_file)
            button = Gtk.Button(label="Install", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
            button.set_sensitive(not c.checking)  # the script ignores a click while it is busy
            button.connect("clicked", lambda *_: self._install(info.key))
        row.add_suffix(button)
        return row

    def _installed_text(self, info: Program, running: list[Program]) -> str:
        apps = self.controller.apps
        state = apps.state[info.key]

        if info in running:
            if apps.updating[info.key]:
                return apps.running_label(info.key)
            return "Running. Close it to remove it."

        note: str | None = None
        if state == "error":
            note = apps.errors[info.key] or LAUNCH_ERROR_FALLBACK
        elif state == "quick":
            note = QUICK_EXIT_NOTE

        if running:
            close_note = f"Close {_join([p.name for p in running])} to remove it."
            if note is not None:
                return f"{note.rstrip('.')}. {close_note}"
            return f"Installed. {close_note}"

        return note if note is not None else "Installed"

    def _missing_text(self, info: Program) -> str:
        text = f"Not installed. {info.summary}."
        if info.before_install:
            text += f" {info.before_install}"
        partner = info.installed_with
        if partner and not self.controller.model.is_installed(partner):
            text += f" Installs {program(partner).name} too."
        return text
