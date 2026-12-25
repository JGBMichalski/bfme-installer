"""The Settings page: system checks, graphics, tools and reset."""

from tests.fake_jobs import idle_controller
from tests.helpers import buttons, descendants, status


def feed(model, *events):
    for event in events:
        model.feed_event(event)


# Settings page


def test_the_advice_about_graphics_drivers_names_the_chosen_backend(gtk):
    from bfme_wizard.ui.pages.settings import cant_check

    vulkan = {title: text for title, text, _command in cant_check("vulkan")}
    opengl = {title: text for title, text, _command in cant_check("opengl")}
    assert "working Vulkan drivers" in vulkan["Graphics drivers"]
    assert "working OpenGL drivers" in opengl["Graphics drivers"]
    assert "switch to OpenGL" in vulkan["Graphics drivers"]
    assert "switch back to Vulkan" in opengl["Graphics drivers"]


class RecordedActions:
    """A stand-in for the window's actions (ui/actions.py) that only writes down what the page asked for."""

    def __init__(self, asked):
        self.asked = asked

    def copy(self, text, toast):
        self.asked.append(("copy", text))

    def copy_diagnostics(self):
        self.asked.append(("copy_diagnostics",))

    def open_logs(self):
        self.asked.append(("open_logs",))

    def open_config(self):
        self.asked.append(("open_config",))

    def confirm_reset(self):
        self.asked.append(("confirm_reset",))

    def confirm_stop_programs(self):
        self.asked.append(("confirm_stop_programs",))

    def change_graphics(self, backend):
        self.asked.append(("change_graphics", backend))

    def change_option(self, option, value):
        self.asked.append(("change_option", option, value))

    def choose_storage(self):
        self.asked.append(("choose_storage",))

    def reset_storage(self):
        self.asked.append(("reset_storage",))


def settings_button_labels(Gtk, graphics):
    from bfme_wizard.ui.pages.settings import SettingsPage

    c = idle_controller()
    c.model.state = "idle"
    c.model.status = status(graphics=graphics)
    page = SettingsPage(c, RecordedActions([]))
    return [b.get_label() for b in buttons(page.view, Gtk)]


def test_the_row_offers_the_other_backend(gtk):
    assert "Use OpenGL" in settings_button_labels(gtk, "vulkan")
    assert "Use Vulkan" in settings_button_labels(gtk, "opengl")


# Settings: the graphics card and the FPS counter


def settings(installed, state="done"):
    from bfme_wizard.ui.pages.settings import SettingsPage

    c = idle_controller()
    c.model.state = state
    c.model.status = installed
    asked = []
    page = SettingsPage(c, RecordedActions(asked))
    return page, asked


def rows_titled(page, kind):
    found = {}

    for widget in descendants(page.view):
        if isinstance(widget, kind):
            found[widget.get_title()] = widget

    return found


def test_the_choice_of_card_is_only_there_with_two_cards(gtk):
    from gi.repository import Adw

    one, _ = settings(status(graphics_cards=1))
    two, _ = settings(status(graphics_cards=2))

    assert "Graphics card" not in rows_titled(one, Adw.ComboRow)
    assert "Graphics card" in rows_titled(two, Adw.ComboRow)


def test_the_rows_show_what_is_saved_and_building_them_saves_nothing(gtk):
    from gi.repository import Adw

    page, asked = settings(status(graphics_cards=2, gpu="integrated", fps_counter=True))
    combos = rows_titled(page, Adw.ComboRow)

    assert combos["Graphics card"].get_selected_item().get_string() == "Built-in card"
    assert rows_titled(page, Adw.SwitchRow)["Show FPS"].get_active()
    assert asked == []


def test_changing_a_row_saves_that_setting(gtk):
    from gi.repository import Adw

    page, asked = settings(status(graphics_cards=2))
    combos = rows_titled(page, Adw.ComboRow)

    combos["Graphics card"].set_selected(1)
    rows_titled(page, Adw.SwitchRow)["Show FPS"].set_active(True)

    assert asked == [("change_option", "gpu", "dedicated"), ("change_option", "fps-counter", 1)]


def test_the_rows_wait_while_the_setup_runs(gtk):
    from gi.repository import Adw

    page, _ = settings(status(graphics_cards=2), state="running")

    for row in [*rows_titled(page, Adw.ComboRow).values(), *rows_titled(page, Adw.SwitchRow).values()]:
        assert not row.get_sensitive(), row.get_title()


def test_show_fps_is_disabled_with_explanation_when_opengl_is_active(gtk):
    from gi.repository import Adw

    vulkan_page, _ = settings(status(graphics="vulkan"))
    vulkan_fps = rows_titled(vulkan_page, Adw.SwitchRow)["Show FPS"]
    assert vulkan_fps.get_sensitive()
    assert vulkan_fps.get_subtitle() == "The frame rate in the corner of the game. Vulkan only."

    opengl_page, _ = settings(status(graphics="opengl", fps_counter=True))
    opengl_fps = rows_titled(opengl_page, Adw.SwitchRow)["Show FPS"]
    assert not opengl_fps.get_sensitive()
    assert opengl_fps.get_active()
    assert opengl_fps.get_subtitle() == (
        "Only available with Vulkan (DXVK). Switch to Vulkan above to show an FPS counter."
    )


def test_the_settings_file_row_opens_it(gtk):
    from gi.repository import Adw

    page, asked = settings(status())

    rows_titled(page, Adw.ActionRow)["Open settings file"].emit("activated")

    assert asked == [("open_config",)]


def test_storage_location_row_shows_default_custom_and_disconnected_states(gtk):
    from gi.repository import Adw

    default_page, asked = settings(status())
    row = rows_titled(default_page, Adw.ActionRow)["Game environment location"]
    assert row.get_subtitle().startswith("Default")
    row_buttons = {b.get_label(): b for b in buttons(row, gtk)}
    assert "Change..." in row_buttons
    assert "Use default" not in row_buttons
    row_buttons["Change..."].emit("clicked")
    assert asked == [("choose_storage",)]

    custom_page, asked = settings(status(storage_path="/run/media/alice/SSD/BFME"))
    row = rows_titled(custom_page, Adw.ActionRow)["Game environment location"]
    assert "/run/media/alice/SSD/BFME" in row.get_subtitle()
    row_buttons = {b.get_label(): b for b in buttons(row, gtk)}
    assert "Use default" in row_buttons
    row_buttons["Use default"].emit("clicked")
    assert asked == [("reset_storage",)]

    missing_page, _ = settings(status(storage_path="/run/media/alice/SSD/BFME", storage_available=False))
    rows = rows_titled(missing_page, Adw.ActionRow)
    assert "(not connected)" in rows["Game environment location"].get_subtitle()
    assert not rows["Stop running programs"].get_sensitive()
    assert not rows["Reset game environment"].get_sensitive()


def test_stop_running_programs_row_is_above_reset_and_enabled_when_ready_or_running(gtk):
    from gi.repository import Adw

    page, asked = settings(status("aio-launcher", prefix_ready=True))
    action_rows = [w for w in descendants(page.view) if isinstance(w, Adw.ActionRow)]
    titles = [r.get_title() for r in action_rows]
    assert titles.index("Stop running programs") == titles.index("Reset game environment") - 1

    stop_row = rows_titled(page, Adw.ActionRow)["Stop running programs"]
    assert stop_row.get_sensitive()
    stop_row.emit("activated")
    assert asked == [("confirm_stop_programs",)]

    # Still sensitive while a tracked program is running (when Reset is disabled).
    page.controller.apps.state["aio-launcher"] = "running"
    page.refresh()
    rows = rows_titled(page, Adw.ActionRow)
    assert rows["Stop running programs"].get_sensitive()
    assert not rows["Reset game environment"].get_sensitive()


def test_stop_running_programs_row_disabled_when_unready_running_setup_or_stopping(gtk):
    from gi.repository import Adw

    # Not ready yet
    unready, _ = settings(status(prefix_ready=False), state="idle")
    assert not rows_titled(unready, Adw.ActionRow)["Stop running programs"].get_sensitive()

    # Setup running
    busy, _ = settings(status("aio-launcher", prefix_ready=True), state="running")
    assert not rows_titled(busy, Adw.ActionRow)["Stop running programs"].get_sensitive()

    # Currently stopping
    page, _ = settings(status("aio-launcher", prefix_ready=True))
    page.controller.stopping_programs = True
    page.refresh()
    stop_row = rows_titled(page, Adw.ActionRow)["Stop running programs"]
    assert not stop_row.get_sensitive()
    assert stop_row.get_subtitle() == "Stopping running programs..."
    assert any(isinstance(w, gtk.Spinner) for w in descendants(stop_row))
