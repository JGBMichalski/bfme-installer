"""The page a running setup shows: step n of N, what it does, and its progress."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk  # noqa: E402

from ...control.controller import Controller
from ...control.model import eta_text, size_text, speed_text
from ...control.steps import STEPS

# Keep clear of the corner Settings button even when the live log drawer is expanded.
CORNER_CLEARANCE = 46
LIVE_LOG_LINES = 200


class RunningPage:
    def __init__(self, controller: Controller) -> None:
        self.controller = controller
        self._last_log_state: tuple[int, int] = (-1, -1)
        self._scroll_pending = False
        self.view = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
            margin_top=CORNER_CLEARANCE,
            margin_bottom=CORNER_CLEARANCE,
            margin_start=24,
            margin_end=24,
        )
        self.view.set_size_request(460, -1)
        self.count = Gtk.Label(css_classes=["dim-label"])
        self.title = Gtk.Label(css_classes=["title-1"], wrap=True, justify=Gtk.Justification.CENTER)
        self.description = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.bar = Gtk.ProgressBar()
        self.note = Gtk.Label(css_classes=["dim-label"], ellipsize=3, max_width_chars=60)
        self.cancel = Gtk.Button(label="Cancel", halign=Gtk.Align.CENTER, margin_top=12)
        self.cancel.connect("clicked", lambda *_: self.controller.cancel())

        self.log_view = Gtk.TextView(
            editable=False,
            cursor_visible=False,
            monospace=True,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=8,
            bottom_margin=8,
            left_margin=10,
            right_margin=10,
        )
        self.log_view.add_css_class("caption")
        self.log_buffer = self.log_view.get_buffer()
        self.log_scroll = Gtk.ScrolledWindow(
            min_content_height=140,
            max_content_height=160,
            propagate_natural_height=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            overflow=Gtk.Overflow.HIDDEN,
            margin_top=6,
        )
        self.log_scroll.add_css_class("card")
        self.log_scroll.set_child(self.log_view)
        self.details_expander = Gtk.Expander(label="Show details", expanded=False, margin_top=8)
        self.details_expander.set_child(self.log_scroll)
        self.details_expander.connect("notify::expanded", self._on_details_toggled)

        for widget in (
            self.count,
            self.title,
            self.description,
            self.bar,
            self.note,
            self.cancel,
            self.details_expander,
        ):
            self.view.append(widget)

    def refresh(self) -> None:
        m = self.controller.model
        defs = m.plan.step_defs
        step_id = m.current or (defs[min(m.plan.done_count, len(defs) - 1)][0])
        self.count.set_text(f"Step {m.step_number} of {len(defs)}")
        self.title.set_text(STEPS.title_of(step_id))
        self.description.set_text(STEPS.description_of(step_id))

        if m.progress is not None:
            self.bar.set_fraction(m.progress / 100)
            parts = [f"{m.progress}%"]

            if m.done_bytes is not None:
                parts.append(size_text(m.done_bytes, m.total_bytes))

            if m.speed is not None:
                parts.append(speed_text(m.speed))

            if m.done_bytes is not None and m.total_bytes is not None and m.speed:
                eta = eta_text(m.total_bytes - m.done_bytes, m.speed)
                if eta:
                    parts.append(eta)

            self.note.set_text(" · ".join(parts))
        elif m.done_bytes is not None or m.speed is not None:
            parts = []

            if m.done_bytes is not None:
                parts.append(size_text(m.done_bytes, None))

            if m.speed is not None:
                parts.append(speed_text(m.speed))

            self.note.set_text(" · ".join(parts))  # a download of unknown size
        elif step_id == "doctor":
            self.note.set_text(m.last_check_message)
        else:
            self.note.set_text("")

        if m.cancel_requested:
            self.cancel.set_label("Stopping...")
        else:
            self.cancel.set_label("Cancel")

        self.cancel.set_sensitive(not m.cancel_requested)
        self._refresh_log()

    def _on_details_toggled(self, expander: Gtk.Expander, _param) -> None:
        if expander.get_expanded():
            self._refresh_log(force=True)
            self._scroll_log_to_bottom()

    def _refresh_log(self, *, force: bool = False) -> None:
        m = self.controller.model
        log_state = (m.log_version, len(m.log))

        if not force and log_state == self._last_log_state:
            return

        self._last_log_state = log_state
        self.log_buffer.set_text(m.log_text(LIVE_LOG_LINES))

        if self.details_expander.get_expanded():
            self._scroll_log_to_bottom()

    def _scroll_log_to_bottom(self) -> None:
        if self._scroll_pending:
            return
        self._scroll_pending = True
        GLib.idle_add(self._apply_log_scroll)

    def _apply_log_scroll(self) -> bool:
        self._scroll_pending = False
        if self.log_view.get_root() is not None and self.details_expander.get_expanded():
            vadj = self.log_scroll.get_vadjustment()
            vadj.set_value(max(0.0, vadj.get_upper() - vadj.get_page_size()))
        return False

    def pulse(self) -> bool:
        """Keeps the bar moving when a step reports no percentage. A timeout callback: it runs again while it returns
        True."""
        m = self.controller.model

        if m.state == "running" and m.progress is None:
            self.bar.pulse()

        return True
