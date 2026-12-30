"""The home screen: a card with Open for each installed program."""

from tests.fake_jobs import idle_controller
from tests.helpers import buttons, labels, status


def feed(model, *events):
    for event in events:
        model.feed_event(event)


# The home screen shows the programs that are installed, each with a button to open it. Installing and removing
# programs is the Programs page's job, and the buttons for the other pages float in the corner of the window's page.

ALL = status("aio-launcher", "arena", "aotr")


class RecordedActions:
    def __init__(self, asked):
        self.asked = asked

    def confirm_stop_programs(self):
        self.asked.append(("confirm_stop_programs",))


def home_page(installed, actions=None):
    from bfme_wizard.ui.pages.home import HomePage

    c = idle_controller()
    c.model.status = installed
    page = HomePage(c, lambda: "1.0.0", actions)
    page.refresh()
    return c, page


def titles(Gtk, installed):
    _c, page = home_page(installed)
    return labels(page.content, Gtk, "title-2")


def test_only_the_installed_programs_have_a_card(gtk):
    assert titles(gtk, ALL) == ["AIO Launcher", "Arena", "Age of the Ring"]
    assert titles(gtk, status("aio-launcher", "arena")) == ["AIO Launcher", "Arena"]
    assert titles(gtk, status("aotr")) == ["Age of the Ring"]
    assert titles(gtk, status("arena")) == ["Arena"]
    assert titles(gtk, status("aio-launcher", "aotr")) == ["AIO Launcher", "Age of the Ring"]


def test_a_program_that_is_not_there_leaves_no_trace_of_itself(gtk):
    _c, page = home_page(status("aio-launcher"))
    text = " ".join(labels(page.content, gtk))
    for word in ("Arena", "Age of the Ring", "Not installed", "Comes with"):
        assert word not in text


def test_every_card_has_one_open_button_and_it_starts_its_own_program(gtk):
    c, page = home_page(ALL)
    opened = []
    c.open_app = opened.append
    found = buttons(page.content, gtk)
    assert [b.get_label() for b in found] == ["Open"] * 3
    for button in found:
        button.emit("clicked")
    assert opened == ["aio-launcher", "arena", "aotr"]


def test_nothing_to_install_or_to_navigate_is_left_on_the_page(gtk):
    # Install belongs to the Programs page; Game folders and Settings are buttons in the corner of the window's page.
    _c, page = home_page(ALL)
    assert {b.get_label() for b in buttons(page.box, gtk)} == {"Open"}


def test_a_running_program_shows_that_and_a_quick_exit_says_so_softly(gtk):
    c, page = home_page(ALL)
    c.apps.state.update({"aio-launcher": "running", "arena": "quick"})
    page.refresh()
    assert [b.get_label() for b in buttons(page.content, gtk)] == ["Stop", "Open", "Open"]
    text = labels(page.content, gtk)
    assert "Running" in text
    assert any("Closed after a few seconds" in line for line in text)


def test_stop_button_on_running_card_confirms_stop_and_disables_while_stopping(gtk):
    asked = []
    c, page = home_page(ALL, RecordedActions(asked))
    c.apps.state["aio-launcher"] = "running"
    page.refresh()

    stop_button = next(b for b in buttons(page.content, gtk) if b.get_label() == "Stop")
    assert stop_button.get_sensitive()
    stop_button.emit("clicked")
    assert asked == [("confirm_stop_programs",)]

    c.stopping_programs = True
    page.refresh()
    stop_button = next(b for b in buttons(page.content, gtk) if b.get_label() == "Stop")
    assert not stop_button.get_sensitive()
    assert "Stopping..." in labels(page.content, gtk)


def test_a_program_that_failed_to_start_shows_the_error_message_and_keeps_open(gtk):
    c, page = home_page(ALL)
    c.apps.state["arena"] = "error"
    c.apps.errors["arena"] = "Arena download failed its checksum check."
    page.refresh()
    assert [b.get_label() for b in buttons(page.content, gtk)] == ["Open"] * 3
    assert "Arena download failed its checksum check." in labels(page.content, gtk, "error")
    assert not any("Closed after a few seconds" in line for line in labels(page.content, gtk))


def test_an_updating_arena_hides_stop_button_and_shows_updating_status_and_download_speed(gtk):
    c, page = home_page(ALL)
    c.apps.state["arena"] = "running"
    c.apps.updating["arena"] = True
    page.refresh()
    assert "Updating..." in labels(page.content, gtk)
    assert "Stop" not in [b.get_label() for b in buttons(page.content, gtk)]

    c.apps.speed["arena"] = 3_200_000
    page.refresh()
    assert "Updating... · 3.2 MB/s" in labels(page.content, gtk)


def test_with_nothing_installed_it_points_at_the_button_that_installs(gtk):
    # Not reachable through a real status (the setup is not complete then), but the page must not be a blank.
    _c, page = home_page(status())
    assert labels(page.content, gtk, "title-2") == []
    assert any("download button" in line for line in labels(page.content, gtk))


def test_the_version_is_at_the_bottom(gtk):
    _c, page = home_page(ALL)
    assert "Version 1.0.0" in labels(page.box, gtk, "caption")


def test_play_offline_section_shows_installed_direct_launch_games_and_starts_them(gtk):
    from bfme_wizard.ui.pages.home import OFFLINE_HINT_WITH_ARENA
    from tests.helpers import descendants

    c, page = home_page(status("aio-launcher", "arena", "aotr", "bfme1", "bfme2", "rotwk", "aotr-games"))
    opened = []
    c.open_game = opened.append

    text = labels(page.content, gtk)
    assert "Play offline" in text
    assert OFFLINE_HINT_WITH_ARENA in text
    assert "BFME" in text
    assert "BFME 2" in text
    assert "Rise of the Witch-king" in text

    linked_boxes = [w for w in descendants(page.content) if isinstance(w, gtk.Box) and w.has_css_class("linked")]
    assert len(linked_boxes) == 1
    assert not linked_boxes[0].get_homogeneous()

    game_buttons = [b for b in buttons(page.content, gtk) if b.get_tooltip_text() and "offline" in b.get_tooltip_text()]
    assert [b.get_tooltip_text() for b in game_buttons] == [
        "Play BFME offline",
        "Play BFME 2 offline",
        "Play Rise of the Witch-king offline",
    ]
    assert all(b.get_hexpand() for b in game_buttons)
    for button in game_buttons:
        button.emit("clicked")
    assert opened == ["bfme1", "bfme2", "rotwk"]


def test_play_offline_hint_omits_arena_when_arena_is_not_installed(gtk):
    from bfme_wizard.ui.pages.home import OFFLINE_HINT_STANDALONE, OFFLINE_HINT_WITH_ARENA

    _c, page = home_page(status("aio-launcher", "bfme1", "bfme2"))
    text = labels(page.content, gtk)
    assert OFFLINE_HINT_STANDALONE in text
    assert OFFLINE_HINT_WITH_ARENA not in text


def test_play_offline_dock_collapses_for_a_single_installed_game(gtk):
    from tests.helpers import descendants

    c, page = home_page(status("aio-launcher", "arena", "bfme2"))
    opened = []
    c.open_game = opened.append

    linked_boxes = [w for w in descendants(page.content) if isinstance(w, gtk.Box) and w.has_css_class("linked")]
    assert linked_boxes == []

    game_buttons = [b for b in buttons(page.content, gtk) if b.get_tooltip_text() and "offline" in b.get_tooltip_text()]
    assert [b.get_tooltip_text() for b in game_buttons] == ["Play BFME 2 offline"]
    assert not game_buttons[0].get_hexpand()
    game_buttons[0].emit("clicked")
    assert opened == ["bfme2"]

    c.games.state["bfme2"] = "running"
    page.refresh()
    assert "BFME 2 · Running" in labels(page.content, gtk)
    assert any(isinstance(w, gtk.Spinner) for w in descendants(page.content))


def test_play_offline_section_is_hidden_when_only_age_of_the_ring_is_installed(gtk):
    _c, page = home_page(status("aotr", "aotr-games"))
    assert "Play offline" not in labels(page.content, gtk)


def test_running_game_on_home_screen_shows_spinner_and_stop_button(gtk):
    from tests.helpers import descendants

    asked = []
    c, page = home_page(status("aio-launcher", "arena", "bfme2", "rotwk"), RecordedActions(asked))
    c.games.state["bfme2"] = "running"
    page.refresh()

    text = labels(page.content, gtk)
    assert "BFME 2 · Running" in text
    assert any(isinstance(w, gtk.Spinner) for w in descendants(page.content))
    # Running state replaces the game button strip in place to avoid double-launches and layout shifts.
    assert [b for b in buttons(page.content, gtk) if b.get_tooltip_text() and "offline" in b.get_tooltip_text()] == []
    stop_button = next(b for b in buttons(page.content, gtk) if b.get_label() == "Stop")
    assert stop_button.get_sensitive()
    stop_button.emit("clicked")
    assert asked == [("confirm_stop_programs",)]

    c.stopping_programs = True
    page.refresh()
    assert "BFME 2 · Stopping..." in labels(page.content, gtk)
    stop_button = next(b for b in buttons(page.content, gtk) if b.get_label() == "Stop")
    assert not stop_button.get_sensitive()


def test_game_quick_exit_and_error_notes_show_on_home_screen_while_keeping_buttons(gtk):
    c, page = home_page(status("aio-launcher", "arena", "bfme1", "bfme2"))
    c.games.state["bfme1"] = "quick"
    c.games.state["bfme2"] = "error"
    c.games.errors["bfme2"] = "BFME 2 is not installed."
    page.refresh()

    assert any(line.startswith("BFME: Closed after a few seconds") for line in labels(page.content, gtk, "warning"))
    assert "BFME 2: BFME 2 is not installed." in labels(page.content, gtk, "error")
    game_buttons = [b for b in buttons(page.content, gtk) if b.get_tooltip_text() and "offline" in b.get_tooltip_text()]
    assert len(game_buttons) == 2


def test_solo_program_card_stays_centered_while_multi_card_rows_fill_dock_width(gtk):
    _c1, solo = home_page(status("aio-launcher", "bfme1", "bfme2"))
    assert solo.content.get_first_child().get_halign() == gtk.Align.CENTER

    _c2, pair = home_page(status("aio-launcher", "arena", "bfme1", "bfme2"))
    assert pair.content.get_first_child().get_halign() == gtk.Align.FILL
