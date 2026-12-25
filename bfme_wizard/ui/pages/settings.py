"""The Settings page: system checks, graphics, tools and reset."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from typing import TYPE_CHECKING

from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ...control.controller import Controller
from ...engine.errors import SetupError
from ...engine.game_options import GameOptions
from ...engine.games import GAMES
from ...engine.paths import Paths
from ..widgets import first_icon, storage_subtitle

if TYPE_CHECKING:
    from ..actions import WindowActions

# The sandbox cannot see these. Advice only, never pass or fail. The drivers named depend on the chosen backend.
# (value, label) of each choice in the Graphics section.
GPU_CHOICES: list[tuple[str | int, str]] = [
    ("auto", "Automatic"),
    ("dedicated", "Dedicated card"),
    ("integrated", "Built-in card"),
]


def cant_check(graphics: str) -> list[tuple[str, str, str]]:
    if graphics == "opengl":
        drivers = (
            "Graphics drivers",
            "The launchers/applications need working OpenGL drivers on your computer. If a game is slow "
            "or does not start, switch back to Vulkan on this page.",
            "glxinfo -B",
        )
    else:
        drivers = (
            "Graphics drivers",
            "The launchers/applications need working Vulkan drivers on your computer. On an older "
            "graphics card, switch to OpenGL on this page.",
            "vulkaninfo --summary",
        )
    return [
        (
            "Firewall",
            "If you cannot host or join games, check that your firewall (ufw or firewalld) allows them.",
            "sudo ufw status",
        ),
        drivers,
    ]


class SettingsPage:
    """Rebuilt only when its content changes, so expanded rows stay open."""

    def __init__(self, controller: Controller, actions: WindowActions) -> None:
        self.controller = controller
        self.actions = actions
        self.view = Adw.ToolbarView()
        self.view.add_top_bar(Adw.HeaderBar())
        self._key = None
        self.refresh()

    def refresh(self, force: bool = False) -> None:
        """Rebuild the page if what it shows changed, or when forced (a row the player changed must show what is saved)."""
        c = self.controller
        m = c.model
        key = (
            tuple(m.check_rows),
            c.checking,
            c.stopping_programs,
            m.state,
            m.environment_ready,
            tuple(c.apps.state.values()),
            c.blocked_reason(),
            c.stop_blocked_reason(),
            m.graphics,
            m.known.gpu,
            m.known.fps_counter,
            m.known.graphics_cards,
            m.known.storage_path,
            m.known.storage_available,
            m.known.storage_free_gb,
        )
        if key == self._key and not force:
            return
        self._key = key
        page = Adw.PreferencesPage()
        page.add(self._checks_group())
        page.add(self._storage_group())
        page.add(self._graphics_group())
        options = self._game_options_group()

        if options is not None:
            page.add(options)

        page.add(self._cant_check_group())
        page.add(self._tools_group())
        self.view.set_content(page)

    def _checks_group(self) -> Adw.PreferencesGroup:
        c, m = self.controller, self.controller.model
        group = Adw.PreferencesGroup(title="System checks")
        rows = m.check_rows
        if not rows:
            group.set_description("Not checked yet.")
        else:
            for cid, level, message, fix in rows:
                if level != "ok":
                    group.add(self._check_row(cid, level, message, fix))
            passed = [r for r in rows if r[1] == "ok"]
            if passed:
                fold = Adw.ExpanderRow(title=f"{len(passed)} check{'s' if len(passed) != 1 else ''} passed")
                fold.add_prefix(self._icon("ok"))
                for cid, level, message, fix in passed:
                    fold.add_row(self._check_row(cid, level, message, fix))
                group.add(fold)
        again = Gtk.Button(halign=Gtk.Align.END, css_classes=["pill"], margin_top=8)
        if c.checking:
            body = Gtk.Box(spacing=8)
            body.append(Gtk.Spinner(spinning=True))
            body.append(Gtk.Label(label="Checking..."))
            again.set_child(body)
        else:
            again.set_label("Check again")
        again.set_sensitive(not c.checking and m.state != "running")
        again.connect("clicked", lambda *_: c.run_checks())
        group.add(again)
        return group

    def _storage_group(self) -> Adw.PreferencesGroup:
        """Build the Storage section showing the game environment location and change controls."""
        group = Adw.PreferencesGroup(
            title="Storage",
            description="Where the game environment and downloads live. External drives must use a Linux filesystem "
            "(such as ext4 or btrfs).",
        )
        m = self.controller.model
        free = self.controller.blocked_reason() is None
        path = m.known.storage_path
        subtitle = storage_subtitle(path, m.known.storage_available, m.known.storage_free_gb)
        row = Adw.ActionRow(
            title="Game environment location", subtitle=GLib.markup_escape_text(subtitle), subtitle_lines=2
        )

        if path:
            reset_button = Gtk.Button(label="Use default", valign=Gtk.Align.CENTER, css_classes=["flat"])
            reset_button.set_sensitive(free)
            reset_button.connect("clicked", lambda *_: self.actions.reset_storage())
            row.add_suffix(reset_button)

        change_button = Gtk.Button(label="Change...", valign=Gtk.Align.CENTER, css_classes=["flat"])
        change_button.set_sensitive(free)
        change_button.connect("clicked", lambda *_: self.actions.choose_storage())
        row.add_suffix(change_button)
        group.add(row)
        return group

    def _graphics_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Graphics",
            description="Vulkan is the default. OpenGL can work better on older graphics cards. Changes take effect the next "
            "time you open a program.",
        )
        m = self.controller.model
        free = self.controller.blocked_reason() is None
        opengl = m.graphics == "opengl"
        row = Adw.ActionRow(
            title="Backend",
            subtitle="OpenGL (WineD3D)" if opengl else "Vulkan (DXVK)",
        )
        button = Gtk.Button(
            label="Use Vulkan" if opengl else "Use OpenGL", valign=Gtk.Align.CENTER, css_classes=["flat"]
        )
        button.set_sensitive(self.controller.blocked_reason() is None)
        button.connect("clicked", lambda *_: self.actions.change_graphics("vulkan" if opengl else "opengl"))
        row.add_suffix(button)
        group.add(row)

        # The choice of card only means something on a computer that has two.
        if m.known.graphics_cards > 1:
            group.add(
                self._choice_row(
                    "Graphics card",
                    "Which card runs the games, on a computer with two.",
                    "gpu",
                    GPU_CHOICES,
                    m.known.gpu,
                    free,
                )
            )

        counter = Adw.SwitchRow(
            title="Show FPS",
            subtitle=(
                "Only available with Vulkan (DXVK). Switch to Vulkan above to show an FPS counter."
                if opengl
                else "The frame rate in the corner of the game. Vulkan only."
            ),
            active=m.known.fps_counter,
            sensitive=free and not opengl,
        )
        counter.connect(
            "notify::active", lambda row, _param: self.actions.change_option("fps-counter", int(row.get_active()))
        )
        group.add(counter)

        return group

    def _game_options_group(self) -> Adw.PreferencesGroup | None:
        """Set one entry of a game's Options.ini, for what the game's own menu does not offer."""
        paths = Paths.of()

        if not paths.storage_available:
            return None

        games = [g for g in GAMES if g.installed(paths)]

        if not games:
            return None

        group = Adw.PreferencesGroup(
            title="Game options",
            description="Set an entry in a game's Options.ini. Most options are in the game's own settings menu. Close the "
            "game first: it saves its options when it exits.",
        )
        names = [name for name, _what in GameOptions.SUGGESTED]
        game_row = Adw.ComboRow(title="Game", model=Gtk.StringList.new([g.name for g in games]))
        option_row = Adw.ComboRow(title="Option", model=Gtk.StringList.new([*names, "Other..."]))
        custom_row = Adw.EntryRow(title="Option name", visible=False)
        value_row = Adw.EntryRow(title="Value", show_apply_button=True)

        def current_name() -> str:
            index = option_row.get_selected()

            if index < len(names):
                return names[index]

            return custom_row.get_text().strip()

        def show_current(*_args) -> None:
            custom_row.set_visible(option_row.get_selected() >= len(names))
            name = current_name()
            what = dict(GameOptions.SUGGESTED).get(name, "")
            option_row.set_subtitle(what)
            saved = GameOptions(paths, games[game_row.get_selected()]).read()
            value_row.set_text(saved.get(name, ""))

        def apply(*_args) -> None:
            live_paths = Paths.of()

            if not live_paths.storage_available:
                self.actions.toast("The game environment drive is not connected.")
                return

            game = games[game_row.get_selected()]
            name = current_name()

            try:
                GameOptions(live_paths, game).set(name, value_row.get_text())
            except SetupError as error:
                self.actions.toast(str(error))
                return

            self.actions.toast(f"{name} saved for {game.name}.")

        game_row.connect("notify::selected", show_current)
        option_row.connect("notify::selected", show_current)
        custom_row.connect("changed", show_current)
        value_row.connect("apply", apply)
        show_current()

        for row in (game_row, option_row, custom_row, value_row):
            group.add(row)

        value_row.set_sensitive(self.controller.blocked_reason() is None)
        return group

    def _choice_row(
        self,
        title: str,
        subtitle: str,
        option: str,
        choices: list[tuple[str | int, str]],
        current: str | int,
        sensitive: bool,
    ) -> Adw.ComboRow:
        """A row to pick one of a few values. Picking one saves it."""
        labels = []
        selected = 0

        for index, (value, label) in enumerate(choices):
            labels.append(label)

            if value == current:
                selected = index

        row = Adw.ComboRow(
            title=title, subtitle=subtitle, model=Gtk.StringList.new(labels), selected=selected, sensitive=sensitive
        )

        # Connected after the current value is set, so building the row saves nothing.
        def picked(combo: Adw.ComboRow, _param) -> None:
            self.actions.change_option(option, choices[combo.get_selected()][0])

        row.connect("notify::selected", picked)
        return row

    def _cant_check_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Can't be checked from here",
            description="This app runs in a sandbox and cannot see these. A green list above does not cover them.",
        )
        for title, advice, command in cant_check(self.controller.model.graphics):
            row = Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(advice), subtitle_lines=3)
            button = Gtk.Button(label="Copy command", valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", lambda _b, cmd=command: self.actions.copy(cmd, "Command copied"))
            row.add_suffix(button)
            group.add(row)
        return group

    def _tools_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(title="Tools")
        for title, subtitle, action in (
            (
                "Copy diagnostics",
                "Version, desktop, graphics, system checks and latest logs (home folder redacted). Check it before you share it.",
                self.actions.copy_diagnostics,
            ),
            ("Open logs folder", "Opens the folder in your file manager.", self.actions.open_logs),
            (
                "Open settings file",
                "Opens config.env in your text editor. Changes apply the next time you open a program.",
                self.actions.open_config,
            ),
        ):
            row = Adw.ActionRow(title=title, subtitle=subtitle, subtitle_lines=2, activatable=True)
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            row.connect("activated", lambda *_, a=action: a())
            group.add(row)
        available = self.controller.model.known.storage_available
        stop_reason = self.controller.stop_blocked_reason()
        if stop_reason is None and not available:
            stop_reason = "Connect the drive to stop running programs."
        elif stop_reason is None and not self.controller.model.environment_ready:
            stop_reason = "Set up the game environment first."
        can_stop = stop_reason is None
        stop_row = Adw.ActionRow(
            title="Stop running programs",
            subtitle=GLib.markup_escape_text(
                "Stopping running programs..."
                if self.controller.stopping_programs
                else (stop_reason or "Force-closes hung games and programs running in the game environment.")
            ),
            subtitle_lines=2,
            activatable=can_stop,
            sensitive=can_stop,
        )
        if self.controller.stopping_programs:
            stop_row.add_suffix(Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER))
        else:
            stop_row.add_suffix(
                Gtk.Image.new_from_icon_name(first_icon("process-stop-symbolic", "media-playback-stop-symbolic"))
            )
        stop_row.connect("activated", lambda *_: self.actions.confirm_stop_programs())
        group.add(stop_row)
        blocked = self.controller.blocked_reason()
        repair_reason = blocked or (None if available else "Connect the drive to repair the game environment.")
        repair = Adw.ActionRow(
            title="Repair game environment",
            subtitle=GLib.markup_escape_text(
                repair_reason
                or "Repairs Proton, registry settings, the Arena overlay, shader cache and shortcuts without deleting "
                "installed games or saves."
            ),
            subtitle_lines=3,
            activatable=repair_reason is None,
            sensitive=repair_reason is None,
        )
        repair.add_suffix(
            Gtk.Image.new_from_icon_name(
                first_icon("preferences-system-symbolic", "view-refresh-symbolic", "go-next-symbolic")
            )
        )
        repair.connect("activated", lambda *_: self.actions.confirm_repair())
        group.add(repair)
        reset_reason = blocked or (None if available else "Connect the drive to reset the game environment.")
        reset = Adw.ActionRow(
            title="Reset game environment",
            subtitle=GLib.markup_escape_text(
                reset_reason or "Deletes the game environment and every game you installed, including Age of the Ring."
            ),
            subtitle_lines=2,
            activatable=reset_reason is None,
            sensitive=reset_reason is None,
        )
        reset.add_css_class("error")
        reset.add_suffix(Gtk.Image.new_from_icon_name("user-trash-symbolic"))
        reset.connect("activated", lambda *_: self.actions.confirm_reset())
        group.add(reset)
        return group

    @staticmethod
    def _icon(level: str) -> Gtk.Image:
        name = {"ok": "emblem-ok-symbolic", "warn": "dialog-warning-symbolic", "fail": "dialog-error-symbolic"}[level]
        image = Gtk.Image.new_from_icon_name(first_icon(name, "dialog-information-symbolic"))
        image.add_css_class({"ok": "success", "warn": "warning", "fail": "error"}[level])
        return image

    def _check_row(self, cid: str, level: str, message: str, fix: str | None) -> Adw.ActionRow:
        row = Adw.ActionRow(title=GLib.markup_escape_text(message), title_lines=3)
        row.add_prefix(self._icon(level))
        if level == "fail" and fix:
            row.set_subtitle(GLib.markup_escape_text(fix))
            row.set_subtitle_lines(5)
            row.add_css_class("monospace")
            button = Gtk.Button(
                icon_name="edit-copy-symbolic",
                valign=Gtk.Align.CENTER,
                css_classes=["flat"],
                tooltip_text="Copy the command",
            )
            button.connect("clicked", lambda *_: self.actions.copy(fix, "Command copied"))
            row.add_suffix(button)
        elif cid == "d3d9" and level == "warn":
            button = Gtk.Button(label="Repair", valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.set_sensitive(
                self.controller.blocked_reason() is None and self.controller.model.known.storage_available
            )
            button.connect("clicked", lambda *_: self.actions.confirm_repair())
            row.add_suffix(button)
        return row
