"""The Programs page: one row per program, with Install when it is missing and Remove when it is installed."""

from bfme_wizard.engine.programs.aotr import DOWNLOAD_GB as AOTR_DOWNLOAD_GB
from tests.fake_jobs import idle_controller
from tests.helpers import buttons, descendants, status, wait_for

ALL = status("aio-launcher", "arena", "aotr")


def make_page(installed, model_state="done", removing=None, apps=None):
    """The page, its controller, every row (the programs, then the tools) and what its buttons asked for."""
    from gi.repository import Adw

    from bfme_wizard.ui.pages.programs import ProgramsPage

    c = idle_controller()
    c.model.status = installed
    c.model.state = model_state
    c.model.removing = removing
    c.apps.state.update(apps or {})
    asked = []
    page = ProgramsPage(
        c,
        install=lambda p: asked.append(("install", p)),
        remove=lambda p: asked.append(("remove", p)),
        open_app=lambda p: asked.append(("open", p)),
        install_file=lambda p: asked.append(("install_file", p)),
    )
    rows = [w for w in descendants(page.view) if isinstance(w, Adw.ActionRow)]
    return c, page, rows, asked


def program_rows(installed, **state):
    """The rows of the programs, before the tools."""
    return make_page(installed, **state)[2][:3]


def rows_of(page):
    """The rows as they are now (a refresh builds new ones)."""
    from gi.repository import Adw

    return [w for w in descendants(page.view) if isinstance(w, Adw.ActionRow)]


def test_a_row_for_every_program_in_the_order_of_the_home_screen(gtk):
    rows = program_rows(ALL)
    assert [r.get_title() for r in rows] == ["AIO Launcher", "Arena", "Age of the Ring"]


def test_an_installed_program_offers_remove_and_a_missing_one_offers_install(gtk):
    rows = program_rows(status("aio-launcher", "arena"))
    assert [[b.get_label() for b in buttons(r, gtk)] for r in rows] == [
        ["Remove"],
        ["Remove"],
        ["Use file...", "Install"],
    ]


def test_install_looks_like_the_main_action_and_remove_like_the_dangerous_one(gtk):
    rows = program_rows(status("aio-launcher"))
    (remove,) = buttons(rows[0], gtk)
    use_file, install = buttons(rows[2], gtk)
    assert remove.has_css_class("destructive-action") and not remove.has_css_class("suggested-action")
    assert install.has_css_class("suggested-action") and not install.has_css_class("destructive-action")
    assert use_file.has_css_class("flat")


def test_use_file_button_asks_to_install_age_of_the_ring_from_a_file(gtk):
    _c, _page, rows, asked = make_page(status("aio-launcher", "arena"))
    use_file, install = buttons(rows[2], gtk)
    use_file.emit("clicked")
    install.emit("clicked")
    assert asked == [("install_file", "aotr"), ("install", "aotr")]


def test_the_buttons_ask_for_their_own_program(gtk):
    _c, _page, rows, asked = make_page(status("aio-launcher", "aotr"))
    for row in rows[:3]:
        for button in buttons(row, gtk):
            button.emit("clicked")
    assert asked == [("remove", "aio-launcher"), ("install", "arena"), ("remove", "aotr")]


def test_each_row_says_whether_the_program_is_there(gtk):
    rows = program_rows(status("aio-launcher", "arena"))
    assert rows[0].get_subtitle() == "Installed"
    assert rows[1].get_subtitle() == "Installed"
    assert rows[2].get_subtitle().startswith("Not installed.")
    assert f"{AOTR_DOWNLOAD_GB} GB" in rows[2].get_subtitle()  # Age of the Ring is a big download


def test_a_missing_program_says_what_installing_it_installs_with_it(gtk):
    # The Arena only plays what the AIO Launcher installs, so the setup installs them together.
    rows = program_rows(status())
    assert "Installs the Arena too" in rows[0].get_subtitle()
    assert "Installs the AIO Launcher too" in rows[1].get_subtitle()
    rows = program_rows(status("aio-launcher"))
    assert "too" not in rows[1].get_subtitle()  # the AIO Launcher is there: nothing else comes
    rows = program_rows(status("arena"))
    assert "too" not in rows[0].get_subtitle()


def test_a_program_that_is_open_cannot_be_removed_and_the_others_say_what_to_close(gtk):
    # Removing one ends the whole Wine session, which would close the open one too: nothing can go until it is closed.
    rows = program_rows(ALL, apps={"arena": "running"})
    assert rows[1].get_subtitle() == "Running. Close it to remove it."
    assert rows[0].get_subtitle() == "Installed. Close the Arena to remove it."
    assert rows[2].get_subtitle() == "Installed. Close the Arena to remove it."
    assert [[b.get_sensitive() for b in buttons(r, gtk)] for r in rows] == [[False], [False], [False]]


def test_with_two_programs_open_it_names_both_in_the_order_of_the_page(gtk):
    rows = program_rows(ALL, apps={"aotr": "running", "aio-launcher": "running"})
    assert rows[1].get_subtitle() == "Installed. Close the AIO Launcher and Age of the Ring to remove it."


def test_a_missing_program_can_still_be_installed_while_another_is_open(gtk):
    # Only removing is dangerous to what is open.
    rows = program_rows(status("aio-launcher", "arena"), apps={"aio-launcher": "running"})
    use_file, install = buttons(rows[2], gtk)
    assert (use_file.get_label(), use_file.get_sensitive()) == ("Use file...", True)
    assert (install.get_label(), install.get_sensitive()) == ("Install", True)


def test_nothing_can_be_changed_while_the_script_is_busy(gtk):
    c, page, _rows, _asked = make_page(status("aio-launcher"))
    assert c.run_checks()
    page.refresh()
    found = [b for r in rows_of(page) for b in buttons(r, gtk)]
    assert sorted(b.get_label() for b in found) == ["Install"] * 4 + ["Remove", "Use file..."]
    assert [b.get_sensitive() for b in found] == [False] * 6
    wait_for(8000, lambda: not c.runner.busy)
    page.refresh()
    assert all(b.get_sensitive() for r in rows_of(page) for b in buttons(r, gtk))


def test_the_program_being_removed_shows_it_and_everything_else_waits(gtk):
    rows = program_rows(ALL, model_state="removing", removing="arena")
    assert rows[1].get_subtitle() == "Removing..."
    assert buttons(rows[1], gtk) == []  # no button to press twice
    assert any(isinstance(w, gtk.Spinner) for w in descendants(rows[1]))
    others = [b for r in (rows[0], rows[2]) for b in buttons(r, gtk)]
    assert [b.get_sensitive() for b in others] == [False, False]


def test_the_page_says_that_games_are_safe(gtk):
    from gi.repository import Adw

    _c, page, _rows, _asked = make_page(ALL)
    preferences = next(w for w in descendants(page.view) if isinstance(w, Adw.PreferencesPage))
    assert "games you installed with the AIO Launcher" in preferences.get_description()


def test_it_is_rebuilt_only_when_what_it_shows_has_changed(gtk):
    # An open dialog or a pressed button must not be pulled away by the window rendering on every line of output.
    c, page, _rows, _asked = make_page(ALL)
    first = page.view.get_content()
    page.refresh()
    assert page.view.get_content() is first
    c.model.status = status("aio-launcher", "arena")
    page.refresh()
    assert page.view.get_content() is not first


# The tools


def test_the_tools_have_a_group_of_their_own_after_the_programs(gtk):
    from gi.repository import Adw

    _c, page, rows, _asked = make_page(status())
    groups = [w for w in descendants(page.view) if isinstance(w, Adw.PreferencesGroup)]
    assert [g.get_title() for g in groups] == ["", "Tools"]
    assert [r.get_title() for r in rows[3:]] == ["Workshop Studio", "Mission Control"]


def test_a_tool_offers_install_or_open_and_remove(gtk):
    rows = make_page(status("workshop"))[2][3:]
    assert [[b.get_label() for b in buttons(r, gtk)] for r in rows] == [["Open", "Remove"], ["Install"]]


def test_the_buttons_ask_for_their_own_tool(gtk):
    _c, _page, rows, asked = make_page(status("workshop"))
    for row in rows[3:]:
        for button in buttons(row, gtk):
            button.emit("clicked")
    assert asked == [("open", "workshop"), ("remove", "workshop"), ("install", "mission-control")]


def test_a_running_tool_cannot_be_opened_again(gtk):
    rows = make_page(status("workshop"), apps={"workshop": "running"})[2][3:]
    assert not buttons(rows[0], gtk)[0].get_sensitive()


def test_a_tool_shows_quick_exit_and_error_notes_in_its_row(gtk):
    c, page, _rows, _asked = make_page(status("workshop", "mission-control"))
    c.apps.state["workshop"] = "quick"
    c.apps.state["mission-control"] = "error"
    c.apps.errors["mission-control"] = "Another setup is already running."
    page.refresh()
    tool_rows = rows_of(page)[3:]
    assert "Closed after a few seconds" in tool_rows[0].get_subtitle()
    assert tool_rows[1].get_subtitle() == "Another setup is already running."
    # Both tools can still be opened again.
    assert buttons(tool_rows[0], gtk)[0].get_sensitive()
    assert buttons(tool_rows[1], gtk)[0].get_sensitive()


def test_a_tool_error_still_shows_while_another_program_is_running(gtk):
    c, page, _rows, _asked = make_page(status("aio-launcher", "workshop"), apps={"aio-launcher": "running"})
    c.apps.state["workshop"] = "error"
    c.apps.errors["workshop"] = "umu-run was not found."
    page.refresh()
    workshop_row = rows_of(page)[3]
    assert workshop_row.get_subtitle() == "umu-run was not found. Close the AIO Launcher to remove it."


def test_updating_arena_updates_its_programs_row_subtitle(gtk):
    c, page, _rows, _asked = make_page(ALL, apps={"arena": "running"})
    c.apps.updating["arena"] = True
    c.apps.speed["arena"] = 2_500_000
    page.refresh()
    assert rows_of(page)[1].get_subtitle() == "Updating... · 2.5 MB/s"
