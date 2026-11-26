"""Dialogs the window shows, built from what they say. No state of their own."""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ..services import whatsnew


def show_whats_new(window: Gtk.Window, notes: list[tuple[str, str]]) -> Adw.AlertDialog:
    """The changelog's notes for each new version, newest first, in one dialog."""
    parts = []

    for version, text in notes:
        body = whatsnew.markup(text)

        # With more than one version, each says which it is.
        if len(notes) > 1:
            body = f"<big><b>{version}</b></big>\n{body}"

        parts.append(body)

    label = Gtk.Label(
        label="\n\n".join(parts), use_markup=True, wrap=True, xalign=0, selectable=True, margin_start=6, margin_end=6
    )
    scroll = Gtk.ScrolledWindow(
        child=label,
        hscrollbar_policy=Gtk.PolicyType.NEVER,
        min_content_height=320,
        propagate_natural_height=True,
        max_content_height=420,
    )
    dialog = Adw.AlertDialog(heading=f"What's new in {notes[0][0]}", extra_child=scroll)
    dialog.add_response("close", "Close")
    dialog.present(window)
    return dialog


def confirm(
    window: Gtk.Window,
    heading: str,
    body: str,
    action: str,
    on_yes: Callable[[], None],
    cancel: str = "Cancel",
    destructive: bool = True,
) -> Adw.AlertDialog:
    """Ask before an action. `action` is the label of the confirm button; `on_yes` runs when it is pressed. Closing the
    dialog or pressing `cancel` does nothing."""
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", cancel)
    dialog.add_response("yes", action)
    if destructive:
        dialog.set_response_appearance("yes", Adw.ResponseAppearance.DESTRUCTIVE)
    else:
        dialog.set_response_appearance("yes", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("cancel")
    dialog.set_close_response("cancel")

    def answered(_dialog: Adw.AlertDialog, response: str) -> None:
        if response == "yes":
            on_yes()

    dialog.connect("response", answered)
    dialog.present(window)
    return dialog


def _on_storage_error_response(
    _dialog: Adw.AlertDialog,
    response: str,
    fix: str,
    on_copy: Callable[[str], None],
) -> None:
    """Copy the suggested fix command when the player presses Copy command."""
    if response == "copy":
        on_copy(fix)


def show_storage_error(
    window: Gtk.Window,
    message: str,
    fix: str | None = None,
    on_copy: Callable[[str], None] | None = None,
) -> Adw.AlertDialog:
    """Explain why a chosen folder cannot hold the game environment, with a copyable fix command when one applies."""
    extra = None

    if fix:
        command = Gtk.Label(
            label=fix,
            wrap=True,
            selectable=True,
            xalign=0,
            css_classes=["monospace", "card"],
            margin_top=4,
            margin_bottom=4,
        )
        command.set_margin_start(8)
        command.set_margin_end(8)
        extra = command

    dialog = Adw.AlertDialog(heading="Cannot use this folder", body=message, extra_child=extra)
    dialog.add_response("close", "Close")

    if fix and on_copy is not None:
        dialog.add_response("copy", "Copy command")
        dialog.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", _on_storage_error_response, fix, on_copy)

    dialog.set_default_response("close")
    dialog.set_close_response("close")
    dialog.present(window)
    return dialog
