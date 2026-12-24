"""The window: the icon buttons in the corner of its page, the pages they open, and what it does while a program is being removed.

Every test builds the real window (no main loop is needed to look at what it would show), so they need GTK and a display.
"""

import glob
import os

import pytest

from bfme_wizard.control.controller import Controller
from bfme_wizard.control.runner import JobRunner
from bfme_wizard.engine.programs.aotr import INSTALLED_GB as AOTR_INSTALLED_GB
from tests.fake_jobs import FakeJobs
from tests.helpers import buttons, descendants, labels, status, wait_for

ALL = status("aio-launcher", "arena", "aotr")
# The icon buttons that lead to the other pages, by tooltip, left to right.
ICON_BUTTONS = ("Install or remove programs", "Game folders", "Settings")
NEAR = 12  # how far from the corner of the page the icon buttons may sit, in pixels


_APP = None


def shared_app():
    """One application for the whole module: an application ID can be registered once per process."""
    global _APP
    if _APP is None:
        from gi.repository import Adw, Gio

        Adw.init()
        _APP = Adw.Application(application_id="org.example.BfmeWindowTest", flags=Gio.ApplicationFlags.NON_UNIQUE)
        _APP.register(None)
    return _APP


@pytest.fixture
def make_window(gtk, tmp_path):
    """Builds windows for the test and destroys them afterwards. Without `jobs` nothing is installed as far as the jobs know."""
    from bfme_wizard.ui import window as ui

    made = []

    def make(jobs=None, installed=None, state="done"):
        if jobs is None:
            (tmp_path / "idle").mkdir(exist_ok=True)
            jobs = FakeJobs(tmp_path / "idle")

        win = ui.WizardWindow(shared_app(), lambda on_change: Controller(JobRunner(), on_change, jobs=jobs))
        made.append(win)
        win.model.status = installed if installed is not None else ALL
        win.model.state = state
        win.render()
        return win

    yield make
    for win in made:
        win.destroy()


@pytest.fixture
def win(make_window):
    return make_window()


@pytest.fixture
def dialogs(gtk, monkeypatch):
    """Collects the dialogs the window presents instead of showing them."""
    from gi.repository import Adw

    presented = []
    monkeypatch.setattr(Adw.AlertDialog, "present", lambda dialog, parent=None: presented.append(dialog))
    return presented


@pytest.fixture
def toasts(monkeypatch):
    """Returns a function that collects the titles of the toasts a window shows instead of showing them."""

    def collect(win):
        titles = []
        monkeypatch.setattr(win.toasts, "add_toast", lambda toast: titles.append(toast.get_title()))
        return titles

    return collect


@pytest.fixture
def fake(tmp_path):
    """The stand-in jobs, with their flags in a folder of their own."""
    (tmp_path / "fake").mkdir()
    return FakeJobs(tmp_path / "fake")


def corner_buttons(win, Gtk):
    """The three icon buttons of the main page, by their tooltip. Looks everywhere on the page, so it finds them wherever
    they were put, and fails if one is there twice or is missing."""
    found = {}
    for button in buttons(win.root_page.get_child(), Gtk):
        tip = button.get_tooltip_text()
        if tip in ICON_BUTTONS:
            assert tip not in found, f"{tip} is on the page twice"
            found[tip] = button
    assert sorted(found) == sorted(ICON_BUTTONS)
    return found


def layout(win, width=640, height=560):
    """Lays the main page out at this size, as the window does when it shows it, without showing anything. Returns a
    function that gives the rectangle (x, y, width, height) of a widget, in the page's own coordinates."""
    page = win.root_page.get_child()
    page.allocate(width, height, -1, None)

    def rect(widget):
        found, bounds = widget.compute_bounds(page)
        assert found, f"{widget} was not laid out"
        return bounds.get_x(), bounds.get_y(), bounds.get_width(), bounds.get_height()

    return rect


# The icon buttons that lead to the other pages. They float in the top right corner of the page, under the header bar,
# and are not in the header bar.


def test_there_are_three_in_one_row_with_settings_in_the_corner(win, gtk):
    found = corner_buttons(win, gtk)
    rect = layout(win)
    assert sorted(found, key=lambda tip: rect(found[tip])[0]) == list(ICON_BUTTONS)  # left to right
    assert len({rect(button)[1] for button in found.values()}) == 1  # one row


def test_none_of_them_is_in_the_header_bar(win, gtk):
    assert [b.get_tooltip_text() for b in buttons(win.header, gtk) if b.get_tooltip_text()] == []


def test_they_float_in_the_top_right_corner_of_the_page_under_the_header_bar(win, gtk):
    found = corner_buttons(win, gtk)
    rect = layout(win)
    page_x, page_y, page_w, page_h = rect(win.stack)  # the page is what is under the header bar and the banners
    _x, header_y, _w, header_h = rect(win.header)
    assert page_y >= header_y + header_h
    for tip, button in found.items():
        x, y, w, h = rect(button)
        assert x >= page_x, tip
        assert x + w <= page_x + page_w, tip
        assert y >= page_y, tip  # under the header bar, on the page
        assert y + h <= page_y + page_h, tip
    x, y, w, _h = rect(found["Settings"])
    assert page_x + page_w - (x + w) <= NEAR  # at the right edge of the page...
    assert y - page_y <= NEAR  # ...and at its top


def test_settings_stays_where_it_is_when_the_other_two_come_and_go(win, gtk):
    win.model.begin_plan(["aio-launcher"])
    places = set()
    for state in ("done", "running", "idle", "done", "failed"):
        win.model.state = state
        win.render()
        places.add(layout(win)(corner_buttons(win, gtk)["Settings"]))
    assert len(places) == 1


def test_they_are_on_the_main_page_only_not_on_the_pages_they_open(win, gtk):
    for show, page in (
        (win.show_programs, lambda: win.programs.view),
        (win.show_settings, lambda: win.settings.view),
    ):
        show()
        assert {b.get_tooltip_text() for b in buttons(page(), gtk)} & set(ICON_BUTTONS) == set()
        win.nav.pop()


def things_on_the_page(win, rect, Gtk):
    """What the visible page shows or lets the player press, as [(description, rectangle)], not counting the icon buttons.
    A label counts for the room its text takes: a centred label has a box as wide as the page, but its text does not."""
    from gi.repository import Adw

    kinds = (Gtk.Label, Gtk.Button, Gtk.CheckButton, Gtk.Image, Gtk.ProgressBar, Gtk.Spinner, Adw.Avatar)
    page = win.stack.get_visible_child()
    own = set()
    for button in corner_buttons(win, Gtk).values():
        own.update([button, *descendants(button)])

    def shown(widget):
        while widget is not page:
            if not widget.get_visible():
                return False
            widget = widget.get_parent()
        return True

    found = []
    for widget in descendants(page):
        if not isinstance(widget, kinds) or widget in own or not shown(widget):
            continue
        x, y, w, h = rect(widget)
        if isinstance(widget, Gtk.Label):
            offset_x, offset_y = widget.get_layout_offsets()
            text = widget.get_layout().get_pixel_extents()[1]
            x, y, w, h = x + offset_x + text.x, y + offset_y + text.y, text.width, text.height
        if w > 0 and h > 0:
            name = widget.get_label() if isinstance(widget, (Gtk.Label, Gtk.Button)) else type(widget).__name__
            found.append((f"{type(widget).__name__} {name!r}", (x, y, w, h)))
    return found


def test_nothing_on_any_page_is_under_them_at_any_size_the_window_can_have(win, gtk):
    win.model.begin_plan(["aio-launcher"])
    page = win.root_page.get_child()
    across, down = gtk.Orientation.HORIZONTAL, gtk.Orientation.VERTICAL
    least_w = page.measure(across, -1)[0]
    least_h = page.measure(down, least_w)[0]  # the smallest the window can be made, as it is now
    for state in (
        "checking",
        "idle",
        "running",
        "cancelled",
        "failed",
        "blocked",
        "unavailable",
        "removing",
        "repairing",
        "done",
    ):
        win.model.state = state
        win.model.removing = "arena" if state == "removing" else None
        win.render()
        for width, height in ((640, 560), (640, 700), (least_w, least_h), (800, least_h)):
            rect = layout(win, width, height)
            for tip, button in corner_buttons(win, gtk).items():
                if not button.get_visible():
                    continue
                bx, by, bw, bh = rect(button)
                for what, (x, y, w, h) in things_on_the_page(win, rect, gtk):
                    assert not (x < bx + bw and bx < x + w and y < by + bh and by < y + h), (
                        f"{state} at {width}x{height}: {what} at {(round(x), round(y), round(w), round(h))} is under the {tip} button"
                    )


def test_the_home_content_stays_centred_above_the_version_line_while_it_keeps_clear_of_them(win):
    # Keeping room at the top for the buttons must not push the cards down: the same room is kept at the bottom.
    rect = layout(win)
    _x, page_top, _w, _h = rect(win.stack)
    _x, content_y, _w, content_h = rect(win.home.content)
    _x, version_y, _w, _h = rect(win.home.version_label)
    room_below = version_y - win.home.version_label.get_margin_top()  # where the room left for the content ends
    assert content_y + content_h / 2 == pytest.approx((page_top + room_below) / 2, abs=1)


@pytest.mark.parametrize(
    "tip, icons_name",
    [
        ("Install or remove programs", "PROGRAMS_ICONS"),
        ("Game folders", "FOLDERS_ICONS"),
        ("Settings", "SETTINGS_ICONS"),
    ],
)
def test_each_has_an_icon_and_no_text(win, gtk, tip, icons_name):
    from bfme_wizard.ui import window as ui

    button = corner_buttons(win, gtk)[tip]
    assert button.get_icon_name() in getattr(ui, icons_name)
    assert button.get_label() is None


def test_the_icons_are_the_ones_the_flatpaks_runtime_has(gtk):
    # The host's icon theme has more than the GNOME runtime: a name only the host knows shows a broken image there.
    runtime = glob.glob(
        os.path.expanduser(
            "~/.local/share/flatpak/runtime/org.gnome.Platform/x86_64/*/*/files/share/icons/Adwaita/symbolic"
        )
    )
    if not runtime:
        pytest.skip("the GNOME runtime is not installed here")
    from bfme_wizard.ui import window as ui

    available = {os.path.basename(p)[:-4] for p in glob.glob(runtime[0] + "/**/*.svg", recursive=True)}
    for icons in (ui.PROGRAMS_ICONS, ui.FOLDERS_ICONS, ui.SETTINGS_ICONS):
        assert icons[0] in available, f"{icons[0]} is first in its list, so it is the one most players see"


def test_the_old_menu_button_is_gone(win, gtk):
    assert not [w for w in descendants(win.root_page.get_child()) if isinstance(w, gtk.MenuButton)]


@pytest.mark.parametrize(
    "state",
    [
        "checking",
        "idle",
        "running",
        "cancelled",
        "failed",
        "blocked",
        "unavailable",
        "removing",
        "repairing",
        "done",
    ],
)
def test_settings_is_always_there_and_the_other_two_belong_to_the_home_screen(win, gtk, state):
    win.model.begin_plan(["aio-launcher"])  # the run page shows a step of the plan
    win.model.state = state
    win.model.removing = "arena" if state == "removing" else None
    win.render()
    shown = {tip: b.get_visible() for tip, b in corner_buttons(win, gtk).items()}
    home = state == "done"
    assert shown == {"Install or remove programs": home, "Game folders": home, "Settings": True}


def test_the_old_buttons_are_gone_from_the_home_screen(win, gtk):
    assert {b.get_label() for b in buttons(win.home.box, gtk)} == {"Open"}


# Pages


@pytest.mark.parametrize(
    "tip, title, attribute",
    [
        ("Install or remove programs", "Programs", "programs"),
        ("Settings", "Settings", "settings"),
        ("Game folders", "Game folders", None),
    ],
)
def test_the_buttons_open_their_pages_and_going_back_forgets_them(win, gtk, tip, title, attribute):
    corner_buttons(win, gtk)[tip].emit("clicked")
    assert win.nav.get_visible_page().get_title() == title
    if attribute:
        assert getattr(win, attribute) is not None
    win.nav.pop()
    if attribute:
        assert getattr(win, attribute) is None
    assert win.nav.get_visible_page() is win.root_page


def test_a_second_press_does_not_stack_another_copy(win):
    win.show_programs()
    win.show_programs()
    assert win.nav.get_navigation_stack().get_n_items() == 2


def test_home_screen_refreshes_directly_launched_game_state_on_render(win, gtk):
    win.model.status = status("aio-launcher", "arena", "bfme2")
    win.render()
    assert "Play offline" in labels(win.home.content, gtk)
    assert "BFME 2 · Running" not in labels(win.home.content, gtk)

    win.controller.games.state["bfme2"] = "running"
    win.render()
    assert "BFME 2 · Running" in labels(win.home.content, gtk)


def test_the_banner_for_a_failed_check_opens_settings(win):
    from bfme_wizard.engine.events import Check

    assert not win.check_banner.get_revealed()
    win.model.feed_event(Check("cpu", "fail", "processor is aarch64; only x86_64 is supported"))
    win.render()
    assert win.check_banner.get_revealed()
    assert win.check_banner.get_button_label() == "Open Settings"
    win.check_banner.emit("button-clicked")
    assert win.nav.get_visible_page().get_title() == "Settings"


def test_popping_a_page_does_not_forget_the_one_underneath_it(win):
    # No button leads from one pushed page to another today, but the bookkeeping must be exact: a page that is still
    # in the stack and forgotten would be pushed a second time, and never refreshed.
    win.show_settings()
    win.show_programs()
    win.nav.pop()
    assert win.programs is None
    assert win.settings is not None
    win.show_settings()  # still open: nothing new is pushed
    assert win.nav.get_navigation_stack().get_n_items() == 2
    win.nav.pop()
    assert win.settings is None


def test_installing_from_the_programs_page_goes_back_to_the_main_page_and_installs_that_program(make_window):
    win = make_window(installed=status("aio-launcher", "arena"))
    asked = []
    win.controller.install = asked.append
    win.show_programs()
    win.actions.install_program("aotr")
    assert win.nav.get_visible_page() is win.root_page
    assert asked == [["aotr"]]
    win.actions.install_program("arena")  # the Arena installs with the AIO Launcher
    assert asked[-1] == ["aio-launcher"]


@pytest.mark.parametrize("state", ["idle", "cancelled", "running", "failed", "blocked"])
def test_the_programs_page_does_not_outlive_the_home_screen(win, state):
    # The last program was removed, or the setup is being started over: there is nothing to manage.
    win.model.begin_plan(["aio-launcher"])
    win.show_programs()
    win.model.state = state
    win.render()
    assert win.nav.get_visible_page() is win.root_page
    assert win.programs is None


def test_the_programs_page_stays_while_the_setup_is_looked_at_again(win):
    win.show_programs()
    for state in ("checking", "done"):
        win.model.state = state
        win.render()
        assert win.nav.get_visible_page().get_title() == "Programs", state


def test_its_rows_hold_still_while_the_answer_is_awaited(win):
    # After a removal the controller forgets what it knew and asks again. For that moment the model says nothing is
    # installed, which must not flash across the rows ("Not installed" three times) before the real answer is there.
    win.show_programs()
    before = [(r.get_title(), r.get_subtitle()) for r in win.programs.rows()]
    win.model.status = None  # what Controller.start does
    win.model.state = "checking"
    win.render()
    assert [(r.get_title(), r.get_subtitle()) for r in win.programs.rows()] == before
    assert not win._programs_page.get_can_pop()  # it is still the removal finishing: no way out yet
    win.model.status = status("aio-launcher", "arena")  # the answer: Age of the Ring is gone
    win.model.state = "done"
    win.render()
    assert [r.get_subtitle()[:13] for r in win.programs.rows()] == ["Installed", "Installed", "Not installed"]
    assert win._programs_page.get_can_pop()


def test_the_page_cannot_be_left_while_a_program_is_removed(win):
    win.show_programs()
    for state in ("removing", "checking"):
        win.model.state, win.model.removing = state, "arena" if state == "removing" else None
        win.render()
        assert not win._programs_page.get_can_pop(), state
    win.model.state = "done"
    win.render()
    assert win._programs_page.get_can_pop()


def test_its_rows_follow_the_model(make_window):
    win = make_window(installed=status("aio-launcher", "arena"))
    win.show_programs()

    def titles():
        return [(r.get_title(), r.get_subtitle()) for r in win.programs.rows()]

    assert titles()[2][0] == "Age of the Ring"
    win.model.status = status("aio-launcher", "arena", "aotr")
    win.render()
    assert titles()[2] == ("Age of the Ring", "Installed")


# Removal


def dialog_for(win, dialogs, program):
    win.actions.confirm_remove(program)
    return dialogs[-1]


def row_button(row, Gtk):
    return [b.get_label() for b in buttons(row, Gtk)][0]


@pytest.mark.parametrize(
    "program, heading",
    [("aio-launcher", "Remove the AIO Launcher?"), ("arena", "Remove the Arena?"), ("aotr", "Remove Age of the Ring?")],
)
def test_the_confirmation_names_the_program_says_what_stays_and_offers_a_way_out(win, dialogs, program, heading):
    from gi.repository import Adw

    dialog = dialog_for(win, dialogs, program)
    assert dialog.get_heading() == heading
    assert "not touched" in dialog.get_body()
    assert "install it again from the Programs page" in dialog.get_body()
    assert "Close the AIO Launcher, the Arena and Age of the Ring first" in dialog.get_body()
    assert dialog.get_response_label("yes") == "Remove"
    assert dialog.get_response_appearance("yes") == Adw.ResponseAppearance.DESTRUCTIVE
    assert (dialog.get_default_response(), dialog.get_close_response()) == ("cancel", "cancel")


def test_the_reset_dialog_also_names_the_aio_launcher_among_the_programs_to_close(win, dialogs):
    win.actions.confirm_reset()
    assert "Close the AIO Launcher, the Arena and Age of the Ring first" in dialogs[-1].get_body()


def test_a_removal_toast_says_the_aio_launcher_in_full(win, toasts):
    win.controller.remove = lambda program, on_done: on_done(True) or True
    shown = toasts(win)
    win.actions.remove("aio-launcher")
    assert shown[-1] == "The AIO Launcher was removed."


def test_what_stays_is_named_with_the_aio_launcher_in_full(win, dialogs):
    # Age of the Ring has a launcher of its own, so "the Launcher" in these sentences could be either one.
    assert (
        "The AIO Launcher, the games and Age of the Ring are not touched."
        in dialog_for(win, dialogs, "arena").get_body()
    )
    assert (
        "The AIO Launcher, the Arena and the games you installed with the AIO Launcher are not touched."
        in dialog_for(win, dialogs, "aotr").get_body()
    )


def test_age_of_the_ring_says_how_much_room_it_gives_back_and_what_it_keeps(win, dialogs):
    dialog = dialog_for(win, dialogs, "aotr")
    assert f"{AOTR_INSTALLED_GB} GB" in dialog.get_body()
    assert "Your settings for it are kept" in dialog.get_body()


def test_cancel_removes_nothing_and_remove_asks_the_controller(win, dialogs):
    asked = []
    win.controller.remove = lambda program, on_done: asked.append(program) or True
    dialog = dialog_for(win, dialogs, "arena")
    dialog.emit("response", "cancel")
    assert asked == []
    dialog.emit("response", "yes")
    assert asked == ["arena"]


def test_a_removal_that_cannot_start_says_why(win, toasts):
    win.controller.apps.state["aio-launcher"] = "running"
    shown = toasts(win)
    win.actions.remove("arena")
    assert "still running" in shown[-1]


def test_the_whole_removal_ends_on_the_home_screen_with_a_toast(make_window, gtk, fake, toasts):
    fake.flag("prefix", "aio-launcher", "arena", "aotr")
    win = make_window(fake, state="checking")
    win.controller.start()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    win.show_programs()
    shown = toasts(win)
    win.actions.remove("arena")
    assert win.model.state == "removing"
    assert win.stack.get_visible_child_name() == "removing"
    assert not win._programs_page.get_can_pop()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    assert shown == ["The Arena was removed."]
    assert win.nav.get_visible_page().get_title() == "Programs"  # still there, now with the Arena as missing
    assert win._programs_page.get_can_pop()
    assert [(r.get_title(), row_button(r, gtk)) for r in win.programs.rows()] == [
        ("AIO Launcher", "Remove"),
        ("Arena", "Install"),
        ("Age of the Ring", "Remove"),
    ]
    assert labels(win.home.content, gtk, "title-2") == ["AIO Launcher", "Age of the Ring"]


def test_removing_the_last_program_lands_on_the_start_page(make_window, fake):
    fake.flag("prefix", "aotr")
    win = make_window(fake, state="checking")
    win.controller.start()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    win.show_programs()
    win.actions.remove("aotr")
    wait_for(8000, lambda: win.model.state == "idle" and not win.controller.runner.busy)
    assert win.nav.get_visible_page() is win.root_page
    assert win.stack.get_visible_child_name() == "start"
    assert win.start.view.get_title() == "Choose what to install"  # the game environment is still ready


def test_a_removal_that_fails_says_so_and_nothing_changes(make_window, fake, toasts):
    fake.flag("prefix", "aio-launcher", "arena", "remove-fails")
    win = make_window(fake, state="checking")
    win.controller.start()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    shown = toasts(win)
    win.actions.remove("aio-launcher")
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    assert shown == ["Could not remove the AIO Launcher: Could not remove it"]
    assert win.model.is_installed("aio-launcher")


def test_the_page_shown_while_it_runs_says_what_is_going(win):
    win.model.state, win.model.removing = "removing", "aotr"
    win.render()
    assert win.stack.get_visible_child_name() == "removing"
    assert win.removing.view.get_title() == "Removing Age of the Ring..."


def test_closing_the_window_in_the_middle_of_a_removal_asks_first(win, dialogs):
    win.model.state, win.model.removing = "removing", "arena"
    assert win._on_close_request(win)  # the window stays
    dialog = dialogs[-1]
    assert dialog.get_heading() == "A program is still being removed"
    assert dialog.get_default_response() == "cancel"
    assert (dialog.get_response_label("cancel"), dialog.get_response_label("yes")) == ("Keep going", "Close anyway")


def test_closing_the_window_otherwise_just_closes(win, dialogs):
    assert not win._on_close_request(win)
    win.model.begin_plan(["aio-launcher"])
    win.model.state = "running"
    assert win._on_close_request(win)
    assert dialogs[-1].get_heading() == "Setup is still running"


def test_stop_and_close_waits_for_worker_cleanup_before_destroying_window(win):
    import subprocess
    import sys
    import threading

    from bfme_wizard.engine.processes import track_process

    win.model.begin_plan(["aio-launcher"])
    win.model.state = "running"
    started = threading.Event()
    child_holder = []

    def job(_emit, cancel):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        child_holder.append(proc)
        with track_process(cancel, proc):
            started.set()
            cancel.wait(30)
            proc.terminate()
            proc.wait(timeout=5)
        return 130

    win.controller.runner.run(job, lambda _e: None, lambda _c: None)
    assert started.wait(timeout=5)

    win._stop_and_close()

    assert child_holder[0].poll() is not None


def test_stop_and_close_works_with_fake_runner(win):
    class FakeRunner:
        busy = True
        terminated = False

        def terminate(self):
            self.terminated = True

    win.model.begin_plan(["aio-launcher"])
    win.model.state = "running"
    fake_runner = FakeRunner()
    win.controller.runner = fake_runner

    win._stop_and_close()

    assert fake_runner.terminated is True


def test_closing_while_background_job_runs_stops_it_without_prompt(win, dialogs):
    class FakeRunner:
        busy = True
        terminated = False

        def terminate(self):
            self.terminated = True

    fake_runner = FakeRunner()
    win.controller.runner = fake_runner

    assert not win._on_close_request(win)
    assert dialogs == []
    assert fake_runner.terminated is True


# Download speed on the running page


def test_a_download_shows_its_percent_and_speed(win):
    from bfme_wizard.engine.events import Progress, Speed, Step

    win.model.begin_plan(["aio-launcher"])
    win.model.begin_job("aio-launcher")

    for event in (Step("aio-launcher", "start"), Progress(42), Speed(3_200_000)):
        win.model.feed_event(event)

    win.render()
    assert win.running.note.get_text() == "42% · 3.2 MB/s"


def test_a_download_of_unknown_size_shows_its_speed_alone(win):
    from bfme_wizard.engine.events import Speed, Step

    win.model.begin_plan(["aio-launcher"])
    win.model.begin_job("aio-launcher")

    for event in (Step("aio-launcher", "start"), Speed(640_000)):
        win.model.feed_event(event)

    win.render()
    assert win.running.note.get_text() == "640 KB/s"


def test_a_download_with_bytes_and_speed_shows_size_and_eta(win):
    from bfme_wizard.engine.events import Progress, Speed, Step

    win.model.begin_plan(["aotr"])
    win.model.begin_job("aotr")

    for event in (
        Step("aotr-download", "start"),
        Progress(38, done_bytes=7_220_000_000, total_bytes=19_000_000_000),
        Speed(4_200_000),
    ):
        win.model.feed_event(event)

    win.render()
    assert win.running.note.get_text() == "38% · 7.2 / 19.0 GB · 4.2 MB/s · ~47 min left"


def test_a_download_with_bytes_only_and_unknown_total_degrades_gracefully(win):
    from bfme_wizard.engine.events import Progress, Speed, Step

    win.model.begin_plan(["aio-launcher"])
    win.model.begin_job("aio-launcher")

    win.model.feed_event(Step("aio-launcher", "start"))
    win.model.feed_event(Progress(50, done_bytes=150_000_000, total_bytes=300_000_000))
    win.render()
    assert win.running.note.get_text() == "50% · 150 / 300 MB"

    win.model.feed_event(Step("arena", "start"))
    win.model.feed_event(Progress(None, done_bytes=12_400_000, total_bytes=None))
    win.model.feed_event(Speed(640_000))
    win.render()
    assert win.running.note.get_text() == "12.4 MB · 640 KB/s"


def test_running_page_cancel_button_says_stopping_when_requested(win):
    from bfme_wizard.engine.events import Step

    win.model.begin_plan(["aio-launcher"])
    win.model.begin_job("aio-launcher")
    win.model.feed_event(Step("aio-launcher", "start"))
    win.render()
    assert win.running.cancel.get_label() == "Cancel"
    assert win.running.cancel.get_sensitive()

    win.model.request_cancel()
    win.render()
    assert win.running.cancel.get_label() == "Stopping..."
    assert not win.running.cancel.get_sensitive()


def test_running_page_live_log_drawer_is_collapsed_updates_lazily_and_clears_corner_buttons(win, gtk, monkeypatch):
    from bfme_wizard.engine.events import Log, Progress, Speed, Step, Warn

    win.model.begin_plan(["aotr"])
    win.model.begin_job("aotr")
    win.model.feed_event(Step("aotr-download", "start"))
    win.model.feed_event(Log("Finding Age of the Ring on ModDB..."))
    win.model.feed_event(Warn("Mirror 1 slow, trying mirror 2."))
    win.render()

    assert not win.running.details_expander.get_expanded()
    assert win.running.details_expander.get_label() == "Show details"

    buf = win.running.log_buffer
    text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
    assert "Finding Age of the Ring on ModDB..." in text
    assert "WARNING: Mirror 1 slow, trying mirror 2." in text

    # Progress and speed ticks do not rewrite the text buffer when the log has not changed.
    writes = []
    real_set_text = buf.set_text

    def spy_set_text(value):
        writes.append(value)
        return real_set_text(value)

    monkeypatch.setattr(buf, "set_text", spy_set_text)
    win.model.feed_event(Progress(10, done_bytes=1_900_000_000, total_bytes=19_000_000_000))
    win.model.feed_event(Speed(4_200_000))
    win.render()
    assert writes == []

    # Expanding and receiving a new log line updates the drawer cleanly and still clears corner buttons.
    win.running.details_expander.set_expanded(True)
    win.model.feed_event(Log("Downloading AotR_Standalone_10.0.0_Installer.zip."))
    win.render()
    updated = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
    assert updated.endswith("Downloading AotR_Standalone_10.0.0_Installer.zip.")

    rect = layout(win, 640, 560)
    bx, by, bw, bh = rect(corner_buttons(win, gtk)["Settings"])
    for what, (x, y, w, h) in things_on_the_page(win, rect, gtk):
        assert not (x < bx + bw and bx < x + w and y < by + bh and by < y + h), f"{what} overlaps Settings button"


# Custom storage location


def test_unavailable_storage_shows_reconnect_page_escapes_markup_and_clears_corner_buttons(make_window, gtk):
    path = "/run/media/alice/Games & Mods <SSD>/BFME"
    win = make_window(
        installed=status(storage_path=path, storage_available=False),
        state="unavailable",
    )

    assert win.stack.get_visible_child_name() == "problem"
    assert win.problem.view.get_title() == "Game environment not connected"
    assert "Games &amp; Mods &lt;SSD&gt;" in win.problem.view.get_description()
    assert {b.get_label() for b in buttons(win.problem.view, gtk)} == {"Try again", "Change location", "Use default"}

    rect = layout(win, 640, 560)
    bx, by, bw, bh = rect(corner_buttons(win, gtk)["Settings"])
    for what, (x, y, w, h) in things_on_the_page(win, rect, gtk):
        assert not (x < bx + bw and bx < x + w and y < by + bh and by < y + h), f"{what} overlaps Settings button"


def test_use_default_from_disconnected_screen_asks_for_confirmation(make_window, gtk, dialogs):
    win = make_window(
        installed=status(storage_path="/run/media/alice/SSD/BFME", storage_available=False),
        state="unavailable",
    )
    asked = []
    win.controller.set_storage = lambda path, on_done: asked.append(path) or True

    use_default = {b.get_label(): b for b in buttons(win.problem.view, gtk)}["Use default"]
    use_default.emit("clicked")

    assert asked == []
    dialog = dialogs[-1]
    assert dialog.get_heading() == "Change game environment location?"
    assert "shortcuts" in dialog.get_body()
    dialog.emit("response", "yes")
    assert asked == [None]


def test_changing_storage_confirms_when_environment_is_ready_and_skips_noops(
    make_window, dialogs, tmp_path, monkeypatch
):
    from bfme_wizard.engine import storage

    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text("1 0 0:1 / / rw - ext4 /dev/sda1 rw\n")
    monkeypatch.setattr(storage, "MOUNTINFO", mountinfo)

    ext = tmp_path / "ext"
    ext.mkdir()
    win = make_window(installed=status("aio-launcher", prefix_ready=True))
    asked = []
    win.controller.set_storage = lambda path, on_done: asked.append(path) or True

    # No-op: already using default.
    win.actions.change_storage(None)
    assert dialogs == [] and asked == []

    # Valid new folder asks for confirmation first.
    win.actions.change_storage(ext)
    assert asked == []
    dialog = dialogs[-1]
    assert dialog.get_heading() == "Change game environment location?"
    assert "not be moved or deleted" in dialog.get_body()
    assert "shortcuts" in dialog.get_body()
    dialog.emit("response", "yes")
    assert asked == [ext]


def test_changing_storage_rejects_portal_path_before_confirmation(make_window, dialogs, monkeypatch):
    from pathlib import Path

    from bfme_wizard.engine import storage

    monkeypatch.setattr(storage, "portal_host_path", lambda _p: "/home/alice/BFME")
    win = make_window(installed=status("aio-launcher", prefix_ready=True))

    win.actions.change_storage(Path("/run/user/1000/doc/abc123/BFME"))

    dialog = dialogs[-1]
    assert dialog.get_heading() == "Cannot use this folder"
    assert "direct access" in dialog.get_body()
    assert dialog.get_response_label("copy") == "Copy command"


def test_blocked_storage_check_in_flatpak_asks_to_restart_and_offers_change_location(make_window, gtk, monkeypatch):
    from bfme_wizard.engine.events import Check, Fix

    monkeypatch.setenv("FLATPAK_ID", "com.jgbmichalski.BfmeInstaller")
    win = make_window(installed=status(), state="blocked")
    win.model.feed_event(Check("storage", "fail", "BFME Installer does not have direct access to that folder."))
    win.model.feed_event(
        Fix("storage", "flatpak override --user --filesystem=/data/bfme com.jgbmichalski.BfmeInstaller")
    )
    win.render()

    assert win.problem.view.get_title() == "Game environment location cannot be used"
    assert {b.get_label() for b in buttons(win.problem.view, gtk) if b.get_label()} == {
        "Close",
        "Change location",
        "Use default",
    }


# Local Age of the Ring zip file


def test_failed_aotr_download_offers_using_an_existing_file_and_clears_corner_buttons(make_window, gtk):
    from bfme_wizard.engine.events import Error

    win = make_window(installed=status(), state="failed")
    win.model.error = Error("aotr-download", "ModDB did not offer a download link. Try again later.")
    win.render()

    assert {b.get_label() for b in buttons(win.problem.view, gtk)} == {
        "Retry",
        "Use existing file...",
        "Back to start",
        "Copy log",
    }
    rect = layout(win, 640, 560)
    bx, by, bw, bh = rect(corner_buttons(win, gtk)["Settings"])
    for what, (x, y, w, h) in things_on_the_page(win, rect, gtk):
        assert not (x < bx + bw and bx < x + w and y < by + bh and by < y + h), f"{what} overlaps Settings button"


def test_failed_local_aotr_unpack_offers_choosing_another_file_or_downloading(make_window, gtk):
    from pathlib import Path

    from bfme_wizard.engine.events import Error

    win = make_window(installed=status("aio-launcher", prefix_ready=True), state="failed")
    win.model.aotr_zip = Path("/home/alice/Downloads/bad.zip")
    win.model.error = Error("aotr-unpack", "This file is incomplete or damaged.")
    win.render()

    found = {b.get_label(): b for b in buttons(win.problem.view, gtk)}
    assert set(found) == {"Retry", "Choose another file...", "Download instead", "Back to home", "Copy log"}

    retried = []
    win.controller.retry_with_aotr_zip = retried.append
    found["Download instead"].emit("clicked")
    assert retried == [None]

    rect = layout(win, 640, 560)
    bx, by, bw, bh = rect(corner_buttons(win, gtk)["Settings"])
    for what, (x, y, w, h) in things_on_the_page(win, rect, gtk):
        assert not (x < bx + bw and bx < x + w and y < by + bh and by < y + h), f"{what} overlaps Settings button"


def test_start_page_with_aotr_file_row_visible_clears_corner_buttons(make_window, gtk):
    win = make_window(installed=status(), state="idle")
    win.start._checks["aotr"].set_active(True)
    win.render()

    assert win.start.aotr_file_group.get_visible()
    rect = layout(win, 640, 560)
    bx, by, bw, bh = rect(corner_buttons(win, gtk)["Settings"])
    for what, (x, y, w, h) in things_on_the_page(win, rect, gtk):
        assert not (x < bx + bw and bx < x + w and y < by + bh and by < y + h), f"{what} overlaps Settings button"


def test_installing_aotr_from_programs_clears_any_previous_local_zip(make_window):
    from pathlib import Path

    win = make_window(installed=status("aio-launcher", "arena"))
    win.model.aotr_zip = Path("/tmp/old.zip")
    asked = []
    win.controller.install = asked.append
    win.show_programs()

    win.actions.install_program("aotr")

    assert win.model.aotr_zip is None
    assert asked == [["aotr"]]


def test_installing_aotr_from_file_on_programs_page_sets_zip_and_starts_install(make_window, monkeypatch):
    from pathlib import Path

    win = make_window(installed=status("aio-launcher", "arena"))
    picked = Path("/home/alice/Downloads/AotR_Standalone_10.0.0_Installer.zip")
    monkeypatch.setattr(win.actions, "choose_aotr_zip", lambda on_picked: on_picked(picked))
    asked = []
    win.controller.install = asked.append
    win.show_programs()

    win.actions.install_program_from_file("aotr")

    assert win.nav.get_visible_page() is win.root_page
    assert win.model.aotr_zip == picked
    assert asked == [["aotr"]]


# Stop running programs


def test_stop_running_programs_confirmation_dialog_and_action(win, dialogs, toasts, gtk):
    from gi.repository import Adw

    win.controller.apps.state["aio-launcher"] = "running"
    win.render()

    stop_button = next(b for b in buttons(win.home.content, gtk) if b.get_label() == "Stop")
    stop_button.emit("clicked")

    dialog = dialogs[-1]
    assert dialog.get_heading() == "Stop running programs?"
    assert "Wine session" in dialog.get_body()
    assert "game environment" in dialog.get_body()
    assert dialog.get_response_label("yes") == "Stop all"
    assert dialog.get_response_appearance("yes") == Adw.ResponseAppearance.DESTRUCTIVE
    assert (dialog.get_default_response(), dialog.get_close_response()) == ("cancel", "cancel")

    called = []
    win.controller.stop_running_programs = lambda on_done=None: (
        called.append(True) or (on_done(True) if on_done else None) or True
    )
    dialog.emit("response", "cancel")
    assert called == []

    shown = toasts(win)
    dialog.emit("response", "yes")
    assert called == [True]
    assert shown == ["Stopped all running programs."]


def test_stop_running_programs_failure_shows_error_toast(make_window, fake, toasts):
    from bfme_wizard.engine.proton import NO_WINE_SERVER

    fake.flag("prefix", "aio-launcher", "stop-session-fails")
    win = make_window(fake, state="done")
    shown = toasts(win)

    win.actions.stop_running_programs()
    wait_for(5000, lambda: not win.controller.stopping_programs and bool(shown))

    assert shown == [NO_WINE_SERVER]


# Repairing the game environment


def test_repair_confirmation_dialog_is_non_destructive_and_reminds_to_close_programs(win, dialogs):
    from gi.repository import Adw

    asked = []
    win.controller.repair = lambda on_done: asked.append(True) or True

    win.actions.confirm_repair()
    dialog = dialogs[-1]

    assert dialog.get_heading() == "Repair the game environment?"
    assert "not deleted" in dialog.get_body()
    assert "Close the AIO Launcher, the Arena and Age of the Ring first" in dialog.get_body()
    assert dialog.get_response_label("yes") == "Repair"
    assert dialog.get_response_appearance("yes") == Adw.ResponseAppearance.SUGGESTED
    assert (dialog.get_default_response(), dialog.get_close_response()) == ("cancel", "cancel")

    dialog.emit("response", "cancel")
    assert asked == []
    dialog.emit("response", "yes")
    assert asked == [True]


def test_repair_shows_busy_page_pops_settings_and_toasts_result(make_window, fake, toasts):
    fake.flag("prefix", "aio-launcher", "arena", "aotr")
    win = make_window(fake, state="checking")
    win.controller.start()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    win.show_settings()
    shown = toasts(win)

    win.actions.repair()

    assert win.nav.get_visible_page() is win.root_page
    assert win.model.state == "repairing"
    assert win.stack.get_visible_child_name() == "repairing"
    assert win.repairing.view.get_title() == "Repairing the game environment..."
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    assert shown == ["The game environment was repaired."]
    assert win.model.is_installed("aio-launcher")
    assert win.model.is_installed("aotr")


def test_failed_repair_toasts_error_and_keeps_home_screen(make_window, fake, toasts):
    fake.flag("prefix", "aio-launcher", "repair-fails")
    win = make_window(fake, state="checking")
    win.controller.start()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)
    shown = toasts(win)

    win.actions.repair()
    wait_for(8000, lambda: win.model.state == "done" and not win.controller.runner.busy)

    assert shown == ["The repair failed: could not repair"]


def test_closing_the_window_while_repairing_asks_first(win, dialogs):
    win.model.state = "repairing"

    assert win._on_close_request(win)
    dialog = dialogs[-1]
    assert dialog.get_heading() == "The game environment is still being repaired"
    assert dialog.get_default_response() == "cancel"
    assert (dialog.get_response_label("cancel"), dialog.get_response_label("yes")) == ("Keep going", "Close anyway")


# Async diagnostics copying


def test_copy_diagnostics_runs_off_main_thread_and_guards_duplicate_clicks(win, toasts, monkeypatch):
    import threading

    from bfme_wizard.services.diagnostics import Diagnostics

    started = threading.Event()
    release = threading.Event()
    calls = []
    copied = []
    shown = toasts(win)

    def fake_report(self, version, model, system=None):
        calls.append((threading.current_thread() is threading.main_thread(), version, model.status))
        started.set()
        release.wait(timeout=5)
        return "BFME Installer diagnostics\nVersion: dev\n"

    monkeypatch.setattr(Diagnostics, "report", fake_report)
    monkeypatch.setattr(
        win.actions, "copy", lambda text, toast: (copied.append((text, toast)), win.actions.toast(toast))
    )

    win.actions.copy_diagnostics()
    assert started.wait(timeout=5)
    # A duplicate click while the first report is still building is ignored.
    win.actions.copy_diagnostics()
    release.set()

    wait_for(5000, lambda: len(copied) == 1)

    assert len(calls) == 1
    assert calls[0][0] is False  # ran on a background thread, not the GTK main thread
    assert copied == [
        (
            "BFME Installer diagnostics\nVersion: dev\n",
            "Diagnostics copied (home folder redacted). Check it before you share it.",
        )
    ]
    assert shown == ["Diagnostics copied (home folder redacted). Check it before you share it."]

    # Once complete, clicking again works normally.
    win.actions.copy_diagnostics()
    wait_for(5000, lambda: len(copied) == 2)
    assert len(calls) == 2


def test_copy_diagnostics_failure_resets_guard_and_shows_error_toast(win, toasts, monkeypatch):
    from bfme_wizard.services.diagnostics import Diagnostics

    shown = toasts(win)
    monkeypatch.setattr(Diagnostics, "report", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    win.actions.copy_diagnostics()
    wait_for(5000, lambda: len(shown) == 1)

    assert shown == ["Could not build diagnostics report."]
    assert win.actions._copying_diagnostics is False
