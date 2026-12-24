"""The Game folders page: one group per game, with its game folder, maps/user data, and patch guidance."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ...engine.games import GAMES
from ...engine.paths import Paths
from ..widgets import first_icon

PATCH_SWITCH_NOTICE = (
    "Don't switch patches in the AIO Launcher after installing a game — it can break BFME 2 under Proton."
)


class GameFoldersPage:
    """Game folders page: one group per game, one row per folder."""

    def __init__(self, open_folder: Callable[[Path], None]) -> None:
        self.view = Adw.ToolbarView()
        self.view.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage(
            title="Game folders",
            description="Open a folder in your file manager to add maps or copy files.",
        )
        # A game that is not installed has no folders to open, so it has no group.
        paths = Paths.of()

        if not paths.storage_available:
            location = GLib.markup_escape_text(str(paths.storage))
            self.view.set_content(
                Adw.StatusPage(
                    title="Game environment not connected",
                    description=f"The folder {location} is not connected. Connect the drive, then open Game folders again.",
                    icon_name=first_icon("drive-harddisk-symbolic", "folder-symbolic", "folder-open-symbolic"),
                )
            )
            return

        visible = [game for game in GAMES if game.has_folders(paths)]

        if not visible:
            self.view.set_content(
                Adw.StatusPage(
                    title="No games installed",
                    description="Install a game with the AIO Launcher or install Age of the Ring, and its folders will be here.",
                    icon_name=first_icon("folder-symbolic", "folder-open-symbolic"),
                )
            )
            return

        for game in visible:
            group = Adw.PreferencesGroup(title=GLib.markup_escape_text(game.name))
            for title, subtitle, target in (
                ("Game folder", "Installed files and patches", game.game_dir(paths)),
                ("Maps and user data", "Maps, replays and settings", game.maps_target(paths)),
            ):
                row = Adw.ActionRow(title=title, subtitle=subtitle, activatable=True)
                row.add_suffix(Gtk.Image.new_from_icon_name("folder-open-symbolic"))
                row.connect("activated", lambda *_, t=target: open_folder(t))
                group.add(row)
            page.add(group)

        has_aio_games = any(game.installed_by == "aio-launcher" for game in visible)
        if has_aio_games:
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            body.append(self._patch_notice())
            page.set_vexpand(True)
            body.append(page)
            self.view.set_content(body)
        else:
            self.view.set_content(page)

    @staticmethod
    def _patch_notice() -> Adw.Clamp:
        card = Gtk.Box(
            spacing=12,
            css_classes=["card"],
            margin_top=12,
            margin_bottom=0,
            margin_start=12,
            margin_end=12,
        )
        inner = Gtk.Box(
            spacing=12,
            margin_top=10,
            margin_bottom=10,
            margin_start=14,
            margin_end=14,
            hexpand=True,
        )
        icon = Gtk.Image.new_from_icon_name(first_icon("dialog-warning-symbolic", "dialog-information-symbolic"))
        icon.add_css_class("warning")
        icon.set_valign(Gtk.Align.CENTER)
        label = Gtk.Label(
            label=PATCH_SWITCH_NOTICE,
            wrap=True,
            xalign=0,
            hexpand=True,
            css_classes=["caption"],
        )
        inner.append(icon)
        inner.append(label)
        card.append(inner)
        return Adw.Clamp(maximum_size=600, tightening_threshold=400, child=card)
