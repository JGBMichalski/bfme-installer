import os

import pytest
from gi.repository import GLib

from bfme_wizard.control.controller import Controller
from bfme_wizard.control.runner import JobRunner
from tests.fake_jobs import FakeJobs


class Fake:
    """A controller driving the stand-in jobs (tests/fake_jobs.py) with their flags in `dir`, and what it was seen doing."""

    def __init__(self, dir):
        self.dir = str(dir)
        self.jobs = FakeJobs(dir)
        self.loop = GLib.MainLoop()
        self.states = []
        self.c = self.controller()

    def controller(self, offer=None):
        return Controller(JobRunner(), self.changed, offer=offer, jobs=self.jobs)

    def changed(self):
        if not self.states or self.states[-1] != self.c.model.state:
            self.states.append(self.c.model.state)

    def run_until(self, state, action):
        action()

        def check():
            if self.c.model.state == state and not self.c.runner.busy:
                self.loop.quit()
                return False
            return True

        GLib.timeout_add(50, check)
        GLib.timeout_add(10000, self.loop.quit)
        self.loop.run()
        assert self.c.model.state == state

    def flag(self, *names):
        self.jobs.flag(*names)

    def calls(self, raw=False):
        """The jobs that ran. The quiet `sync_shortcuts` after every status is left out unless `raw`: it has tests of its
        own (Shortcuts), and the tests that read this are about which jobs ran."""
        calls = list(self.jobs.calls)
        return calls if raw else [c for c in calls if c != "sync_shortcuts"]

    def started(self, *flags):
        """Removal: a setup with these installed (everything by default), on its home screen."""
        self.flag(*(flags or EVERYTHING))
        self.run_until("done", self.c.start)

    def remove(self, program, results=None):
        results = [] if results is None else results
        accepted = []
        self.run_until("done", lambda: accepted.append(self.c.remove(program, results.append)))
        assert accepted == [True]
        return results


EVERYTHING = ("prefix", "aio-launcher", "arena", "aotr")


@pytest.fixture
def fake(tmp_path):
    return Fake(tmp_path)


# Flow
def test_fresh_start_then_install_the_aio_launcher(fake):
    fake.run_until("idle", fake.c.start)
    assert not fake.c.model.paused
    fake.flag("checks-pass")
    fake.run_until("done", lambda: fake.c.install(["aio-launcher"]))
    assert fake.c.model.plan.done_count == 6
    assert fake.calls() == ["status", "prepare", "install aio-launcher"]
    assert fake.c.model.is_installed("aio-launcher")
    assert fake.c.model.plan.just_finished


def test_already_installed_starts_on_done(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)


def test_a_ready_environment_is_not_set_up_again(fake):
    fake.flag("prefix", "checks-pass")
    fake.run_until("idle", fake.c.start)
    assert fake.c.model.environment_ready
    fake.run_until("done", lambda: fake.c.install(["aio-launcher"]))
    assert fake.calls() == ["status", "install aio-launcher"]


def test_nothing_chosen_installs_nothing(fake):
    fake.run_until("idle", fake.c.start)
    fake.c.install([])
    assert (fake.c.model.state, fake.c.runner.busy, fake.calls()) == ("idle", False, ["status"])


def test_blocked_then_recheck_continues_the_plan(fake):
    fake.run_until("blocked", lambda: fake.c.install(["aio-launcher"]))
    assert [(p.message, p.command) for p in fake.c.model.problems] == [("not enough room", "free some space")]
    fake.run_until("blocked", fake.c.recheck)  # still not fixed
    assert len(fake.c.model.problems) == 1
    fake.flag("checks-pass")
    fake.run_until("done", fake.c.recheck)  # fixed: the recheck carries on into the plan
    assert fake.c.model.problems == []
    assert fake.calls()[-2:] == ["prepare", "install aio-launcher"]


def test_failure_then_retry_runs_the_job_that_failed(fake):
    fake.flag("checks-pass", "flaky")
    fake.run_until("failed", lambda: fake.c.install(["aio-launcher"]))
    assert fake.c.model.failed_step == "runner"
    assert "Failed (exit 22)." in fake.c.model.log_text()
    fake.run_until("done", fake.c.retry)
    assert fake.c.model.error is None
    assert fake.calls() == ["prepare", "prepare", "install aio-launcher"]


def test_a_retry_does_not_repeat_the_jobs_that_finished(fake):
    fake.flag("checks-pass", "aio-launcher-flaky")
    fake.run_until("failed", lambda: fake.c.install(["aio-launcher"]))
    assert fake.c.model.failed_step == "aio-launcher"
    fake.run_until("done", fake.c.retry)
    assert fake.calls() == ["prepare", "install aio-launcher", "install aio-launcher"]


def test_stopping_pauses_the_setup_and_resume_carries_on_with_the_aio_launcher(fake):
    fake.flag("checks-pass", "cancel-once")
    fake.run_until("cancelled", lambda: fake.c.install(["aio-launcher"]))
    assert fake.c.model.paused
    fake.run_until("done", fake.c.resume)
    assert fake.calls() == ["prepare", "install aio-launcher", "install aio-launcher"]


def test_choosing_the_same_again_after_a_stop_picks_up_where_it_stopped(fake):
    # The start page button is install() for both Install and Resume.
    fake.flag("checks-pass", "cancel-once")
    fake.run_until("cancelled", lambda: fake.c.install(["aio-launcher"]))
    fake.run_until("done", lambda: fake.c.install(["aio-launcher"]))
    assert fake.calls() == ["prepare", "install aio-launcher", "install aio-launcher"]  # no second prepare


def test_a_different_choice_after_a_stop_starts_a_new_plan(fake):
    fake.flag("checks-pass", "cancel-once")
    fake.run_until("cancelled", lambda: fake.c.install(["aio-launcher"]))
    fake.run_until("done", lambda: fake.c.install(["aotr"]))
    # The jobs report the prepared environment, so the new plan skips it.
    assert fake.c.model.plan.jobs == ["aotr"]
    assert fake.calls() == ["prepare", "install aio-launcher", "install aotr"]


def test_a_cancel_pressed_during_the_last_step_of_a_job_does_not_start_the_next_job(fake):
    fake.flag("checks-pass")
    fake.c.install(["aio-launcher", "aotr"])
    fake.c.model.request_cancel()  # as the Cancel button does; the job has no step left to stop before
    fake.run_until("cancelled", lambda: None)
    assert fake.calls() == ["prepare"]
    # The same choice resumes at the next job.
    fake.run_until("done", lambda: fake.c.install(["aio-launcher", "aotr"]))
    assert fake.calls() == ["prepare", "install aio-launcher", "install aotr"]


def test_a_second_install_while_running_is_ignored(fake):
    fake.flag("checks-pass")
    fake.c.install(["aio-launcher"])
    fake.c.install(["aio-launcher"])  # ignored: the first is still running
    fake.c.start()  # also ignored
    GLib.timeout_add(5000, fake.loop.quit)
    GLib.timeout_add(50, lambda: (fake.loop.quit(), False)[1] if fake.c.model.state == "done" else True)
    fake.loop.run()
    assert fake.c.model.state == "done"
    assert fake.calls().count("prepare") == 1


# Age of the Ring
def test_alone_it_installs_neither_the_aio_launcher_nor_the_arena(fake):
    fake.flag("checks-pass")
    fake.run_until("idle", fake.c.start)
    fake.run_until("done", lambda: fake.c.install(["aotr"]))
    assert fake.calls() == ["status", "prepare", "install aotr"]
    m = fake.c.model
    assert m.is_installed("aotr")
    assert not m.is_installed("aio-launcher")
    assert not m.is_installed("arena")
    assert m.plan.just_finished


def test_with_the_aio_launcher_it_comes_last(fake):
    fake.flag("checks-pass")
    fake.run_until("done", lambda: fake.c.install(["aotr", "aio-launcher"]))
    assert fake.calls() == ["prepare", "install aio-launcher", "install aotr"]
    assert fake.c.model.is_installed("aotr") and fake.c.model.is_installed("aio-launcher")


def test_a_failed_download_knows_what_the_jobs_before_it_installed(fake):
    # Regression: its exit said "Back to start" with the AIO Launcher already installed, because it went by the
    # status taken when the app opened. Each job reports where things stand, so leaving lands where it says.
    fake.flag("moddb-down", "checks-pass")
    fake.run_until("idle", fake.c.start)
    assert not fake.c.model.has_home_screen
    fake.run_until("failed", lambda: fake.c.install(["aio-launcher", "aotr"]))
    assert fake.c.model.has_home_screen
    assert fake.calls() == ["status", "prepare", "install aio-launcher", "install aotr"]  # learned without asking again
    fake.run_until("done", fake.c.back_home)  # and it really is the home screen


def test_when_modddb_cannot_be_used_the_download_step_fails_with_the_reason(fake):
    fake.flag("moddb-down", "prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    fake.run_until("failed", lambda: fake.c.install(["aotr"]))
    assert fake.c.model.failed_step == "aotr-download"
    assert fake.c.model.error.message == "ModDB did not offer a download link. Try again later."


def test_from_the_home_screen_it_goes_straight_to_the_download(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    before = fake.calls()
    fake.run_until("done", lambda: fake.c.install(["aotr"]))
    assert fake.calls() == [*before, "install aotr"]  # the rest is there
    assert fake.c.model.plan.started_from_home


def test_a_failed_check_is_retried_with_a_new_download(fake):
    fake.flag("prefix", "aio-launcher", "aotr-bad")
    fake.run_until("done", fake.c.start)
    fake.run_until("failed", lambda: fake.c.install(["aotr"]))
    assert fake.c.model.failed_step == "aotr-unpack"
    assert "incomplete" in fake.c.model.error.message
    fake.run_until("done", fake.c.retry)  # runs the Age of the Ring install again, not the setup
    assert fake.c.model.is_installed("aotr")
    assert [c for c in fake.calls() if c.startswith("install aotr")] == ["install aotr", "install aotr"]


def test_back_home_looks_at_the_setup_again(fake):
    fake.flag("prefix", "aio-launcher", "aotr-bad")
    fake.run_until("done", fake.c.start)
    fake.run_until("failed", lambda: fake.c.install(["aotr"]))
    fake.run_until("done", fake.c.back_home)
    assert not fake.c.model.is_installed("aotr")


def test_leaving_a_failed_first_setup_goes_back_to_the_start_page(fake):
    fake.flag("moddb-down", "checks-pass")
    fake.run_until("failed", lambda: fake.c.install(["aotr"]))
    assert not fake.c.model.has_home_screen
    fake.run_until("idle", fake.c.back_home)  # nothing is installed yet, so there is no home screen
    assert fake.c.model.environment_ready  # but the environment is ready, and says so
    assert fake.c.model.plan.selection == ("aotr",)


# Shortcuts: a shortcut lives exactly as long as its program, so the wizard brings them in line with what is installed
# every time it starts, whichever page comes next.
def test_a_start_with_something_installed_does_it_before_the_quiet_checks(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    assert fake.calls(raw=True) == ["status", "sync_shortcuts", "check"]


def test_a_start_with_nothing_installed_does_it_too(fake):
    # The last program to go takes the home screen with it, and its shortcut must not be missed for that.
    fake.run_until("idle", fake.c.start)
    assert fake.calls(raw=True) == ["status", "sync_shortcuts"]


def test_a_program_removed_by_hand_is_noticed_at_the_next_start(fake):
    fake.flag("prefix", "aio-launcher", "aotr")
    fake.run_until("done", fake.c.start)
    os.unlink(os.path.join(fake.dir, "aotr"))  # the player deleted Age of the Ring
    fake.run_until("done", fake.c.start)  # and opens the wizard again
    assert fake.calls(raw=True).count("sync_shortcuts") == 2
    assert not fake.c.model.is_installed("aotr")


def test_the_only_program_removed_by_hand_is_noticed_too(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    os.unlink(os.path.join(fake.dir, "aio-launcher"))
    fake.run_until("idle", fake.c.start)  # no home screen any more: the start page
    assert fake.calls(raw=True) == ["status", "sync_shortcuts", "check", "status", "sync_shortcuts"]


def test_reset_removes_the_programs_and_then_looks_again_so_the_shortcuts_follow(fake):
    fake.flag("prefix", "aio-launcher", "aotr")
    fake.run_until("done", fake.c.start)
    results = []
    fake.run_until("idle", lambda: fake.c.reset(results.append))
    assert results == [True]
    assert fake.calls(raw=True)[-3:] == ["reset", "status", "sync_shortcuts"]


def test_a_shortcut_of_a_program_that_is_gone_is_removed_before_the_install_page_comes_up(fake):
    # Clicking the Age of the Ring shortcut after the mod was deleted: the shortcut goes, and the wizard offers it again.
    fake.flag("prefix", "aio-launcher")
    fake.c = fake.controller(offer="aotr")
    fake.run_until("done", fake.c.start)
    assert fake.calls(raw=True) == ["status", "sync_shortcuts", "install aotr"]


def test_installing_does_not_add_a_run_of_its_own(fake):
    # The jobs write the shortcuts of what they install themselves, so the wizard asks once per start.
    fake.flag("checks-pass")
    fake.run_until("idle", fake.c.start)
    fake.run_until("done", lambda: fake.c.install(["aio-launcher"]))
    assert fake.calls(raw=True) == ["status", "sync_shortcuts", "prepare", "install aio-launcher"]


def test_what_the_shortcut_job_says_stays_out_of_the_log(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    assert "Shortcuts are up to date" not in fake.c.model.log_text()


def test_a_failing_run_changes_nothing_for_the_player(fake):
    # Shortcuts are optional, so the wizard still starts.
    fake.flag("prefix", "aio-launcher", "shortcuts-fails")
    fake.run_until("done", fake.c.start)
    assert fake.c.model.error is None
    assert not fake.c.checking
    assert fake.calls(raw=True) == ["status", "sync_shortcuts", "check"]  # and the checks still run


def test_the_page_waits_for_the_shortcuts_so_its_buttons_never_meet_a_busy_job(fake):
    # Shown first, its buttons would do nothing while a job ran. So the first time the home screen is rendered,
    # the shortcuts have been brought in line and no job is running.
    fake.flag("prefix", "aio-launcher")
    first = []

    def changed():
        if fake.c.model.state == "done" and not first:
            first.append(("sync_shortcuts" in fake.calls(raw=True), fake.c.runner.busy))

    fake.c._on_change = changed
    fake.run_until("done", fake.c.start)
    assert first == [(True, False)]


def test_the_start_page_waits_too(fake):
    first = []

    def changed():
        if fake.c.model.state == "idle" and not first:
            first.append(("sync_shortcuts" in fake.calls(raw=True), fake.c.runner.busy))

    fake.c._on_change = changed
    fake.run_until("idle", fake.c.start)
    assert first == [(True, False)]


# Graphics
def test_switching_backends_saves_the_choice_and_reports_it(fake):
    fake.run_until("idle", fake.c.start)
    results = []
    fake.run_until("idle", lambda: fake.c.set_graphics("opengl", results.append))
    assert results == [True]
    assert (fake.c.model.graphics, fake.c.model.graphics_label) == ("opengl", "OpenGL (WineD3D)")
    assert "switch_graphics opengl" in fake.calls()


def test_it_is_refused_while_the_setup_or_a_program_runs(fake):
    fake.run_until("idle", fake.c.start)
    calls = list(fake.calls())
    fake.c.model.state = "running"
    assert not fake.c.set_graphics("opengl", lambda ok: None)
    fake.c.model.state = "done"
    fake.c.apps.state["aio-launcher"] = "running"
    assert not fake.c.set_graphics("opengl", lambda ok: None)
    assert fake.calls() == calls


def test_an_unknown_backend_is_not_run(fake):
    fake.run_until("idle", fake.c.start)
    assert not fake.c.set_graphics("direct3d", lambda ok: None)


# Removal: taking one program out of the game environment, from the Programs page.
def test_a_program_goes_and_the_others_stay(fake):
    fake.started()
    assert fake.remove("arena") == [True]
    m = fake.c.model
    assert [m.is_installed(p) for p in ("aio-launcher", "arena", "aotr")] == [True, False, True]
    assert fake.calls() == ["status", "check", "remove arena", "status", "check"]


@pytest.mark.parametrize("program", ["aio-launcher", "arena", "aotr"])
def test_each_program_can_go_by_itself(fake, program):
    fake.started()
    assert fake.remove(program) == [True]
    gone = [p for p in ("aio-launcher", "arena", "aotr") if not fake.c.model.is_installed(p)]
    assert gone == [program]


def test_the_window_sees_it_as_a_state_of_its_own_and_then_looks_at_the_setup_again(fake):
    fake.started()
    fake.states.clear()
    fake.remove("aio-launcher")
    assert fake.states == ["removing", "checking", "done"]


def test_the_last_program_to_go_leaves_the_start_page_with_a_ready_environment(fake):
    fake.started("prefix", "aotr")
    fake.states.clear()
    fake.run_until("idle", lambda: fake.c.remove("aotr", lambda ok: None))
    assert (fake.c.model.environment_ready, fake.c.model.has_home_screen) == (True, False)
    assert fake.states[-1] == "idle"


def test_a_failed_removal_says_what_went_wrong_and_looks_again(fake):
    fake.started()
    fake.flag("remove-fails")
    seen = []
    fake.run_until(
        "done", lambda: fake.c.remove("aio-launcher", lambda ok: seen.append((ok, fake.c.model.error.message)))
    )
    assert seen == [(False, "Could not remove it")]
    assert fake.c.model.is_installed("aio-launcher")  # nothing was deleted
    assert fake.c.model.error is None  # and the home screen is not an error page


def test_it_is_refused_while_the_setup_runs_or_a_program_is_open_or_a_job_is_running(fake):
    fake.started()
    before = fake.calls()
    fake.c.model.state = "running"
    assert not fake.c.remove("arena", lambda ok: None)
    fake.c.model.state = "done"
    fake.c.apps.state["aio-launcher"] = "running"
    assert not fake.c.remove("arena", lambda ok: None)
    fake.c.apps.state["aio-launcher"] = "idle"
    fake.c.run_checks()
    assert not fake.c.remove("arena", lambda ok: None)
    fake.run_until("done", lambda: None)
    assert fake.calls()[len(before) :] == ["check"]  # only the checks ran


def test_only_a_program_can_be_removed(fake):
    fake.started()
    for name in ("everything", "prefix", "", "BFME2", "aio_launcher_install"):
        assert not fake.c.remove(name, lambda ok: None), name
    assert [c for c in fake.calls() if c.startswith("remove")] == []


def test_the_reason_it_waits_is_told(fake):
    fake.started()
    fake.c.model.state = "removing"
    assert "being removed" in fake.c.blocked_reason()
    fake.c.model.state = "running"
    assert "setup is running" in fake.c.blocked_reason()


def test_a_program_that_was_removed_can_be_installed_again(fake):
    fake.started()
    fake.remove("aio-launcher")
    fake.flag("checks-pass")
    fake.run_until("done", lambda: fake.c.install(["aio-launcher"]))
    assert fake.c.model.is_installed("aio-launcher")


# Offer: what a shortcut wanted, when the setup could not just start it.
@pytest.mark.parametrize(
    "entry, program", [("aio-launcher", "aio-launcher"), ("arena", "aio-launcher"), ("aotr", "aotr")]
)
def test_an_entry_for_a_program_that_is_not_installed_installs_it_right_away(fake, entry, program):
    fake.flag("checks-pass")
    fake.c = fake.controller(offer=entry)
    fake.run_until("done", fake.c.start)
    assert fake.calls() == ["status", "prepare", f"install {program}"]  # the game environment first, as it is missing
    assert fake.c.model.is_installed(entry)


def test_no_entry_chooses_nothing(fake):
    fake.run_until("idle", fake.c.start)
    assert fake.c.model.plan.selection == ()


def test_the_age_of_the_ring_entry_installs_it_on_a_complete_setup(fake):
    fake.flag("prefix", "aio-launcher")
    fake.c = fake.controller(offer="aotr")
    fake.run_until("done", fake.c.start)
    assert fake.calls() == ["status", "install aotr"]  # no system checks first: it goes straight to the download


def test_but_only_once(fake):
    fake.flag("moddb-down", "prefix", "aio-launcher")
    fake.c = fake.controller(offer="aotr")
    fake.run_until("failed", fake.c.start)
    fake.run_until("done", fake.c.back_home)
    assert fake.calls().count("install aotr") == 1


def test_the_age_of_the_ring_entry_does_nothing_when_it_is_installed(fake):
    fake.flag("prefix", "aio-launcher", "aotr")
    fake.c = fake.controller(offer="aotr")
    fake.run_until("done", fake.c.start)


def test_an_aio_launcher_entry_on_a_complete_setup_installs_it_too(fake):
    fake.flag("prefix", "aotr")
    fake.c = fake.controller(offer="aio-launcher")
    fake.run_until("done", fake.c.start)
    assert fake.calls() == ["status", "install aio-launcher"]
    assert fake.c.model.is_installed("aio-launcher")


def test_an_arena_entry_installs_the_arena_when_only_it_is_gone(fake):
    # The AIO Launcher is there, so the check must be about the Arena itself; its job is the AIO Launcher's.
    fake.flag("prefix", "aio-launcher")
    fake.c = fake.controller(offer="arena")
    fake.run_until("done", fake.c.start)
    assert fake.calls() == ["status", "install aio-launcher"]
    assert fake.c.model.is_installed("arena")


def test_an_entry_does_nothing_when_the_status_check_fails(fake):
    fake.flag("prefix")
    fake.c = fake.controller(offer="aotr")
    fake.jobs.status = lambda emit, cancel=None: 1
    fake.run_until("idle", fake.c.start)
    assert "install aotr" not in fake.calls()


# Age of the Ring downloaded by the app


def test_the_app_downloads_it_and_installs_it_without_the_player(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    fake.run_until("done", lambda: fake.c.install(["aotr"]))
    assert [c for c in fake.calls() if c.startswith("install aotr")] == ["install aotr"]
    assert fake.c.model.is_installed("aotr")


def test_a_chosen_local_aotr_zip_is_passed_to_the_job_and_cleared_when_done(fake, tmp_path):
    zip_path = tmp_path / "AotR_Standalone_10.0.0_Installer.zip"
    fake.flag("checks-pass", "moddb-down")
    fake.run_until("idle", fake.c.start)
    fake.c.set_aotr_zip(zip_path)
    assert fake.c.model.aotr_zip == zip_path

    fake.run_until("done", lambda: fake.c.install(["aio-launcher", "aotr"]))

    assert fake.calls() == ["status", "prepare", "install aio-launcher", f"install aotr {zip_path}"]
    assert fake.c.model.is_installed("aotr")
    assert fake.c.model.aotr_zip is None


def test_a_failed_moddb_download_can_be_retried_with_a_local_zip(fake, tmp_path):
    zip_path = tmp_path / "AotR_Standalone_10.0.0_Installer.zip"
    fake.flag("prefix", "aio-launcher", "moddb-down")
    fake.run_until("done", fake.c.start)
    fake.run_until("failed", lambda: fake.c.install(["aotr"]))
    assert fake.c.model.failed_step == "aotr-download"

    fake.run_until("done", lambda: fake.c.retry_with_aotr_zip(zip_path))

    assert fake.calls()[-2:] == ["install aotr", f"install aotr {zip_path}"]
    assert fake.c.model.is_installed("aotr")
    assert fake.c.model.aotr_zip is None


def test_a_failed_local_zip_can_be_retried_by_downloading_from_moddb(fake, tmp_path):
    zip_path = tmp_path / "bad.zip"
    fake.flag("prefix", "aio-launcher", "aotr-bad")
    fake.run_until("done", fake.c.start)
    fake.c.set_aotr_zip(zip_path)
    fake.run_until("failed", lambda: fake.c.install(["aotr"]))
    assert fake.c.model.failed_step == "aotr-unpack"
    assert fake.c.model.aotr_zip == zip_path

    fake.run_until("done", lambda: fake.c.retry_with_aotr_zip(None))

    assert fake.calls()[-2:] == [f"install aotr {zip_path}", "install aotr"]
    assert fake.c.model.is_installed("aotr")
    assert fake.c.model.aotr_zip is None


# The other graphics settings


def test_a_setting_is_saved_then_the_setup_is_looked_at_again(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    results = []

    fake.run_until("done", lambda: results.append(fake.c.set_option("fps-counter", 1, results.append)))

    assert results == [True, True]
    assert "change_option fps-counter 1" in fake.calls()
    assert fake.c.model.known.fps_counter


def test_a_setting_is_refused_while_the_setup_runs(fake):
    fake.flag("prefix", "aio-launcher")
    fake.run_until("done", fake.c.start)
    fake.c.model.state = "running"

    assert not fake.c.set_option("fps-counter", 1)


# Custom storage location


def test_disconnected_storage_enters_unavailable_without_touching_shortcuts_or_reinstalling(fake):
    fake.flag("prefix", "aio-launcher", "storage-missing")
    (fake.jobs.dir / "storage").write_text("/run/media/alice/SSD/BFME")
    fake.c = fake.controller(offer="aotr")

    fake.run_until("unavailable", fake.c.start)

    assert fake.c.model.known.storage_path == "/run/media/alice/SSD/BFME"
    assert not fake.c.model.known.storage_available
    assert fake.calls(raw=True) == ["status"]  # no sync_shortcuts, no install


def test_set_storage_saves_folder_and_refreshes_status(fake):
    from pathlib import Path

    fake.run_until("idle", fake.c.start)
    results = []

    fake.run_until(
        "idle",
        lambda: fake.c.set_storage(
            Path("/run/media/alice/SSD/BFME"), lambda ok, err, fix: results.append((ok, err, fix))
        ),
    )

    assert results == [(True, None, None)]
    assert fake.c.model.known.storage_path == "/run/media/alice/SSD/BFME"


def test_set_storage_failure_reports_error_and_fix_without_mutating_model(fake):
    from pathlib import Path

    from bfme_wizard.engine.events import Error

    fake.flag("storage-portal")
    fake.run_until("idle", fake.c.start)
    original_error = Error("runner", "previous failure")
    fake.c.model.error = original_error
    results = []

    fake.run_until(
        "idle",
        lambda: fake.c.set_storage(Path("/home/alice/BFME"), lambda ok, err, fix: results.append((ok, err, fix))),
    )

    assert len(results) == 1
    ok, err, fix = results[0]
    assert ok is False
    assert "direct access" in err
    assert "flatpak override" in fix
    assert fake.c.model.error is original_error
    assert "storage" not in fake.c.model.fixes


def test_set_storage_adopting_a_complete_prefix_transitions_to_done(fake):
    from pathlib import Path

    fake.run_until("idle", fake.c.start)
    fake.flag("prefix", "aotr")

    fake.run_until("done", lambda: fake.c.set_storage(Path("/run/media/alice/SSD/BFME")))

    assert fake.c.model.is_installed("aotr")
    assert fake.c.model.known.storage_path == "/run/media/alice/SSD/BFME"


# Opening programs through AppLauncher


def test_opening_a_program_forwards_logs_and_warnings_and_surfaces_setup_errors(fake):
    from bfme_wizard.engine.events import Error, Log, Warn
    from tests.helpers import wait_for

    fake.started()

    def failing_open(program, emit, cancel=None):
        emit(Warn("Could not check for Arena updates. Starting the installed version."))
        emit(Log("ERROR: Arena download failed its checksum check."))
        emit(Error(None, "Arena download failed its checksum check."))
        return 1

    fake.c.apps.open_program = failing_open
    fake.c.open_app("arena")
    wait_for(5000, lambda: fake.c.apps.state["arena"] != "running")

    assert fake.c.apps.state["arena"] == "error"
    assert fake.c.apps.errors["arena"] == "Arena download failed its checksum check."
    assert fake.c.model.error is None  # setup model error stays untouched
    assert "WARNING: Could not check for Arena updates." in fake.c.model.log_text()
    assert "ERROR: Arena download failed its checksum check." in fake.c.model.log_text()


# Stopping running programs


def test_stop_running_programs_works_while_a_program_is_running_and_guards_double_click(fake):
    import threading

    from bfme_wizard.engine.events import Done, Log
    from tests.helpers import wait_for

    fake.started()
    fake.c.apps.state["aio-launcher"] = "running"

    started = threading.Event()
    release = threading.Event()
    orig_stop = fake.jobs.stop_session

    def slow_stop(emit, cancel=None):
        started.set()
        release.wait(timeout=5)
        emit(Log("Stopped all running programs."))
        emit(Done())
        fake.jobs.calls.append("stop_session")
        return 0

    fake.jobs.stop_session = slow_stop
    results = []

    assert fake.c.stop_running_programs(results.append) is True
    assert fake.c.stopping_programs is True
    assert fake.c.blocked_reason() is not None
    # A second click while already stopping is ignored.
    assert fake.c.stop_running_programs(results.append) is False

    assert started.wait(timeout=5)
    release.set()
    wait_for(5000, lambda: not fake.c.stopping_programs and bool(results))

    fake.jobs.stop_session = orig_stop
    assert results == [True]
    assert fake.c.last_stop_error is None
    assert "stop_session" in fake.calls()
    assert "Stopped all running programs." in fake.c.model.log_text()


def test_stop_running_programs_works_when_no_tracked_program_is_running(fake):
    from tests.helpers import wait_for

    fake.started()
    assert not fake.c.apps.any_running
    results = []

    assert fake.c.stop_running_programs(results.append) is True
    wait_for(5000, lambda: not fake.c.stopping_programs and bool(results))

    assert results == [True]
    assert "stop_session" in fake.calls()


def test_stop_running_programs_is_refused_while_setup_removing_or_runner_busy(fake):
    fake.started()
    before = list(fake.calls())

    fake.c.model.state = "running"
    assert fake.c.stop_running_programs(lambda ok: None) is False

    fake.c.model.state = "removing"
    assert fake.c.stop_running_programs(lambda ok: None) is False

    fake.c.model.state = "repairing"
    assert fake.c.stop_running_programs(lambda ok: None) is False

    fake.c.model.state = "done"
    assert fake.c.run_checks() is True
    assert fake.c.stop_running_programs(lambda ok: None) is False
    fake.run_until("done", lambda: None)

    assert "stop_session" not in fake.calls()[len(before) :]


def test_stop_running_programs_failure_reports_false_and_preserves_setup_error(fake):
    from bfme_wizard.engine.proton import NO_WINE_SERVER
    from tests.helpers import wait_for

    fake.started()
    fake.flag("stop-session-fails")
    results = []

    assert fake.c.stop_running_programs(results.append) is True
    wait_for(5000, lambda: not fake.c.stopping_programs and bool(results))

    assert results == [False]
    assert fake.c.last_stop_error == NO_WINE_SERVER
    assert fake.c.model.error is None
    assert f"WARNING: {NO_WINE_SERVER}" in fake.c.model.log_text()


# Repairing the game environment


def test_repair_transitions_through_repairing_keeps_programs_and_refreshes_checks(fake):
    fake.started()
    fake.states.clear()
    results = []

    fake.run_until("done", lambda: assert_accepted(fake.c.repair(results.append)))

    assert results == [True]
    assert fake.states == ["repairing", "checking", "done"]
    assert fake.calls(raw=True)[-4:] == ["repair", "status", "sync_shortcuts", "check"]
    assert fake.c.model.is_installed("aio-launcher")
    assert fake.c.model.is_installed("arena")
    assert fake.c.model.is_installed("aotr")


def assert_accepted(value):
    assert value is True


def test_repair_failure_reports_error_and_refreshes_status(fake):
    fake.started()
    fake.flag("repair-fails")
    seen = []

    fake.run_until(
        "done",
        lambda: assert_accepted(fake.c.repair(lambda ok: seen.append((ok, fake.c.model.error.message)))),
    )

    assert seen == [(False, "could not repair")]
    assert fake.c.model.error is None
    assert fake.c.model.is_installed("aio-launcher")


def test_repair_is_refused_while_blocked_or_when_storage_is_unavailable(fake):
    fake.started()
    before = fake.calls()

    fake.c.model.state = "running"
    assert not fake.c.repair(lambda ok: None)

    fake.c.model.state = "removing"
    assert not fake.c.repair(lambda ok: None)

    fake.c.model.state = "repairing"
    assert "being repaired" in fake.c.blocked_reason()
    assert not fake.c.repair(lambda ok: None)

    fake.c.model.state = "done"
    fake.c.apps.state["aio-launcher"] = "running"
    assert not fake.c.repair(lambda ok: None)
    fake.c.apps.state["aio-launcher"] = "idle"

    fake.c.model.status = fake.c.model.known.__class__(
        prefix_ready=False,
        programs=frozenset(),
        games=frozenset(),
        complete=False,
        storage_path="/run/media/alice/SSD/BFME",
        storage_available=False,
    )
    assert not fake.c.repair(lambda ok: None)
    assert fake.calls() == before


# Opening games directly through Controller.open_game


def test_controller_tracks_only_direct_launch_games(fake):
    assert list(fake.c.games.state) == ["bfme1", "bfme2", "rotwk"]
    assert "aotr-games" not in fake.c.games.state


def test_opening_a_game_blocks_mutating_actions_until_it_exits(fake):
    import threading

    from tests.helpers import wait_for

    fake.started()
    release = threading.Event()
    entered = threading.Event()

    def slow_game(key, emit, cancel=None):
        entered.set()
        release.wait(5)
        return 0

    fake.c.games.open_program = slow_game
    fake.c.open_game("bfme2")
    assert entered.wait(5)

    assert fake.c.games.state["bfme2"] == "running"
    assert fake.c.games.any_running
    assert fake.c.blocked_reason() == "A game is still running."
    assert not fake.c.remove("arena", lambda ok: None)
    assert not fake.c.reset(lambda ok: None)
    assert not fake.c.set_graphics("opengl")
    assert not fake.c.set_option("fps-counter", 1)

    release.set()
    wait_for(5000, lambda: fake.c.games.state["bfme2"] != "running")
    assert fake.c.blocked_reason() is None


def test_opening_a_game_forwards_logs_and_surfaces_setup_errors(fake):
    from bfme_wizard.engine.events import Error, Log
    from tests.helpers import wait_for

    fake.started()

    def failing_game(key, emit, cancel=None):
        emit(Log("ERROR: BFME 2 is not installed."))
        emit(Error(None, "BFME 2 is not installed."))
        return 1

    fake.c.games.open_program = failing_game
    fake.c.open_game("bfme2")
    wait_for(5000, lambda: fake.c.games.state["bfme2"] != "running")

    assert fake.c.games.state["bfme2"] == "error"
    assert fake.c.games.errors["bfme2"] == "BFME 2 is not installed."
    assert fake.c.model.error is None
    assert "ERROR: BFME 2 is not installed." in fake.c.model.log_text()
