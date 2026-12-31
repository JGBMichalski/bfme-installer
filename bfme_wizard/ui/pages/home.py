"""The home screen: a card for each installed program and quick-launch buttons for installed games."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ...control.apps import GAME_LAUNCH_ERROR_FALLBACK, LAUNCH_ERROR_FALLBACK, QUICK_EXIT_NOTE
from ...control.controller import Controller
from ...engine.games import GAMES, Game
from ...engine.programs import PROGRAMS, Program
from ..widgets import clear, first_icon, pill, program_icon

if TYPE_CHECKING:
    from ..actions import WindowActions

# What the page says when there is no card to show. A complete setup always has one, so this is only a safety net.
NOTHING_INSTALLED = "Nothing is installed. Use the download button at the top to install a program."
CARD_ICON_SIZE = 64
# The window floats its icon buttons in the top right corner of the page: 6 pixels from the top, and 34 high.
CORNER_CLEARANCE = 46
OFFLINE_HINT_WITH_ARENA = "Single-player only · Use the Arena for online play"
OFFLINE_HINT_STANDALONE = "Single-player only"
STOP_TOOLTIP = "Stop all running programs and games in the game environment"


class HomePage:
    """One card for each program that is installed. Installing and removing programs is the Programs page's job."""

    def __init__(
        self,
        controller: Controller,
        version: Callable[[], str],
        actions: WindowActions | None = None,
    ) -> None:
        self.controller, self.version, self.actions = controller, version, actions
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            vexpand=True,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            margin_start=24,
            margin_end=24,
            margin_top=CORNER_CLEARANCE,
            margin_bottom=CORNER_CLEARANCE,
        )
        scrolled = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vexpand=True,
            child=self.content,
        )
        self.version_label = Gtk.Label(
            css_classes=["caption", "dim-label"], halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=12
        )
        self.box.append(scrolled)
        self.box.append(self.version_label)

    def refresh(self) -> None:
        clear(self.content)
        self.version_label.set_text(f"Version {self.version()}")
        line = self.controller.model.games_line
        if line:
            self.content.append(
                Gtk.Label(label=line, wrap=True, justify=Gtk.Justification.CENTER, css_classes=["heading"])
            )
        installed = [info for info in PROGRAMS if self.controller.model.is_installed(info.key)]
        if not installed:
            self.content.append(
                Gtk.Label(
                    label=NOTHING_INSTALLED,
                    wrap=True,
                    justify=Gtk.Justification.CENTER,
                    css_classes=["dim-label"],
                    max_width_chars=40,
                )
            )
            return
        cards = Gtk.Box(
            spacing=16,
            homogeneous=True,
            halign=Gtk.Align.FILL if len(installed) >= 2 else Gtk.Align.CENTER,
        )
        for info in installed:
            cards.append(self._card(info))
        self.content.append(cards)

        playable = [game for game in GAMES if game.direct_launch and game.key in self.controller.model.known.games]
        if playable:
            self.content.append(self._games_dock(playable))

    def _games_dock(self, playable: list[Game]) -> Gtk.Widget:
        """Compact card dock for launching installed direct-launch games offline."""
        has_arena = self.controller.model.is_installed("arena")
        hint_text = OFFLINE_HINT_WITH_ARENA if has_arena else OFFLINE_HINT_STANDALONE
        games_tracker = self.controller.games
        stopping = self.controller.stopping_programs
        running_games = [game for game in playable if games_tracker.state.get(game.key) == "running"]
        notes: list[tuple[str, str]] = []

        for game in playable:
            state = games_tracker.state.get(game.key, "idle")
            if state == "quick":
                notes.append(("warning", f"{game.name}: {QUICK_EXIT_NOTE}"))
            elif state == "error":
                error = games_tracker.errors.get(game.key) or GAME_LAUNCH_ERROR_FALLBACK
                notes.append(("error", f"{game.name}: {error}"))

        heading = Gtk.Label(label="Play offline", css_classes=["heading"], halign=Gtk.Align.START)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.FILL, css_classes=["card"])
        card.update_relation(
            [Gtk.AccessibleRelation.LABELLED_BY],
            [Gtk.AccessibleList.new_from_list([heading])],
        )
        inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_top=14,
            margin_bottom=14,
            margin_start=18,
            margin_end=18,
        )

        if len(playable) == 1:
            row = Gtk.Box(spacing=16, valign=Gtk.Align.CENTER)
            text_col = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=2,
                hexpand=True,
                valign=Gtk.Align.CENTER,
            )
            text_col.append(heading)
            text_col.append(
                Gtk.Label(
                    label=hint_text,
                    wrap=True,
                    xalign=0,
                    halign=Gtk.Align.START,
                    css_classes=["caption", "dim-label"],
                )
            )
            row.append(text_col)
            if running_games:
                row.append(self._running_inline(running_games, stopping))
            else:
                row.append(self._game_button(playable[0], expand=False))
            inner.append(row)
        else:
            header = Gtk.Box(spacing=12, valign=Gtk.Align.BASELINE_CENTER)
            header.append(heading)
            header.append(
                Gtk.Label(
                    label=hint_text,
                    wrap=True,
                    justify=Gtk.Justification.RIGHT,
                    xalign=1,
                    halign=Gtk.Align.END,
                    hexpand=True,
                    css_classes=["caption", "dim-label"],
                )
            )
            inner.append(header)

            if running_games:
                running_row = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
                status_box = Gtk.Box(
                    spacing=8,
                    hexpand=True,
                    halign=Gtk.Align.START,
                    valign=Gtk.Align.CENTER,
                )
                status_box.append(Gtk.Spinner(spinning=True))
                status_box.append(
                    Gtk.Label(
                        label=self._running_games_label(running_games, stopping),
                        halign=Gtk.Align.START,
                    )
                )
                running_row.append(status_box)
                running_row.append(self._dock_stop_button(stopping))
                inner.append(running_row)
            else:
                strip = Gtk.Box(css_classes=["linked"], homogeneous=False, halign=Gtk.Align.FILL)
                for game in playable:
                    strip.append(self._game_button(game, expand=True))
                inner.append(strip)

        for css_class, message in notes:
            inner.append(
                Gtk.Label(
                    label=message,
                    wrap=True,
                    xalign=0,
                    halign=Gtk.Align.START,
                    css_classes=["caption", css_class],
                )
            )

        card.append(inner)
        return card

    def _game_button(self, game: Game, *, expand: bool) -> Gtk.Button:
        button = Gtk.Button(
            hexpand=expand,
            valign=Gtk.Align.CENTER,
            tooltip_text=f"Play {game.name} offline",
        )
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"Play {game.name} offline"])
        button.set_child(
            Adw.ButtonContent(
                icon_name=first_icon("media-playback-start-symbolic", "go-next-symbolic"),
                label=game.name,
            )
        )
        button.connect("clicked", lambda *_, key=game.key: self.controller.open_game(key))
        return button

    def _running_inline(self, running_games: list[Game], stopping: bool) -> Gtk.Widget:
        box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER, halign=Gtk.Align.END)
        box.append(Gtk.Spinner(spinning=True))
        box.append(Gtk.Label(label=self._running_games_label(running_games, stopping)))
        box.append(self._dock_stop_button(stopping))
        return box

    def _dock_stop_button(self, stopping: bool) -> Gtk.Button:
        stop_button = Gtk.Button(
            label="Stop",
            valign=Gtk.Align.CENTER,
            css_classes=["flat", "error"],
            tooltip_text=STOP_TOOLTIP,
        )
        stop_button.update_property([Gtk.AccessibleProperty.LABEL], ["Stop all running programs and games"])
        stop_button.set_sensitive(not stopping and self.controller.stop_blocked_reason() is None)
        stop_button.connect("clicked", lambda *_: self._stop_programs())
        return stop_button

    @staticmethod
    def _running_games_label(running_games: list[Game], stopping: bool) -> str:
        names = ", ".join(game.name for game in running_games)
        return f"{names} · Stopping..." if stopping else f"{names} · Running"

    def _card(self, info: Program) -> Gtk.Widget:
        name = info.key
        apps = self.controller.apps
        state = apps.state[name]
        inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=10,
            margin_top=18,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
        )
        inner.append(program_icon(info, CARD_ICON_SIZE))
        inner.append(Gtk.Label(label=info.title, css_classes=["title-2"]))
        inner.append(
            Gtk.Label(
                label=info.summary,
                wrap=True,
                justify=Gtk.Justification.CENTER,
                css_classes=["dim-label"],
                max_width_chars=20,
            )
        )
        if state == "running":
            stopping = self.controller.stopping_programs
            updating = apps.updating.get(name, False)
            running = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=4, margin_bottom=4)
            running.append(Gtk.Spinner(spinning=True))
            running.append(Gtk.Label(label="Stopping..." if stopping else apps.running_label(name)))
            inner.append(running)
            if not updating:
                stop_button = Gtk.Button(
                    label="Stop",
                    halign=Gtk.Align.CENTER,
                    css_classes=["flat", "error"],
                    tooltip_text="Force-close running programs in the game environment",
                )
                stop_button.set_sensitive(not stopping and self.controller.stop_blocked_reason() is None)
                stop_button.connect("clicked", lambda *_: self._stop_programs())
                inner.append(stop_button)
        else:
            inner.append(pill("Open", lambda n=name: self.controller.open_app(n)))
        if state == "quick":
            inner.append(
                Gtk.Label(
                    label=QUICK_EXIT_NOTE,
                    wrap=True,
                    justify=Gtk.Justification.CENTER,
                    css_classes=["caption", "warning"],
                    max_width_chars=26,
                )
            )
        elif state == "error":
            inner.append(
                Gtk.Label(
                    label=apps.errors[name] or LAUNCH_ERROR_FALLBACK,
                    wrap=True,
                    justify=Gtk.Justification.CENTER,
                    css_classes=["caption", "error"],
                    max_width_chars=26,
                )
            )
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"])
        card.append(inner)
        return card

    def _stop_programs(self) -> None:
        if self.actions is not None:
            self.actions.confirm_stop_programs()
