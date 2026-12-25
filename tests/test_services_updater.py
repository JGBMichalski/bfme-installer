import os
import stat

import pytest
from gi.repository import GLib

from bfme_wizard.services.updater import (
    Updater,
    is_newer,
    parse_version,
)


def test_parse():
    assert parse_version("v0.2.3") == (0, 2, 3)
    assert parse_version("10.0.12") == (10, 0, 12)
    for bad in ("dev", "", None, "1.2", "1.2.3-rc1", "v1.2.3.4"):
        assert parse_version(bad) is None, bad


def test_newer_compares_numbers_not_text():
    assert is_newer("0.2.10", "0.2.9")
    assert is_newer("v1.0.0", "0.9.9")
    assert not is_newer("0.2.2", "0.2.2")
    assert not is_newer("0.2.1", "0.2.2")


def test_nothing_is_newer_for_a_development_build_or_a_bad_answer():
    assert not is_newer("0.2.3", "dev")
    assert not is_newer(None, "0.2.2")
    assert not is_newer("garbage", "0.2.2")


def test_redirect():
    assert Updater.version_from_redirect("https://github.com/o/r/releases/tag/v0.2.3\n") == "0.2.3"
    assert Updater.version_from_redirect("") is None
    assert Updater.version_from_redirect("https://github.com/o/r/releases") is None


def test_installed_version_from_the_metainfo(tmp_path):
    (tmp_path / "x.Y.metainfo.xml").write_text(
        '<releases>\n  <release version="0.2.2" date="2026-10-06"/>\n</releases>'
    )
    assert Updater.installed_version("x.Y", str(tmp_path)) == "0.2.2"
    assert Updater.installed_version("missing.App", str(tmp_path)) is None
    (tmp_path / "dev.App.metainfo.xml").write_text('<release version="dev" date="2026-10-06"/>')
    assert Updater.installed_version("dev.App", str(tmp_path)) is None


FAKE_CURL = """#!/usr/bin/env bash
case "$FAKE_CURL_MODE" in
  new)  printf 'https://github.com/o/r/releases/tag/v0.3.0' ;;
  same) printf 'https://github.com/o/r/releases/tag/v0.2.2' ;;
  none) printf '' ;;
  fail) exit 6 ;;
esac
"""


@pytest.fixture
def run_check(tmp_path, monkeypatch):
    """Runs a check against a fake curl on the PATH that answers as `mode` says."""
    curl = tmp_path / "curl"
    curl.write_text(FAKE_CURL)
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")

    def run(mode, app_id="com.example.App", local="0.2.2"):
        monkeypatch.setenv("FAKE_CURL_MODE", mode)
        loop, states = GLib.MainLoop(), []
        updater = Updater(app_id, lambda: (states.append(updater.state), loop.quit()), local=local)
        updater.check()
        GLib.timeout_add(1500, loop.quit)
        loop.run()
        return updater, states

    return run


def test_a_newer_release_makes_an_update_available(run_check):
    u, states = run_check("new")
    assert (u.state, u.remote, states) == ("available", "0.3.0", ["available"])


def test_the_same_release_changes_nothing(run_check):
    u, states = run_check("same")
    assert (u.state, states) == ("idle", [])


@pytest.mark.parametrize("mode", ("none", "fail"))
def test_no_answer_and_curl_errors_change_nothing(run_check, mode):
    assert run_check(mode)[0].state == "idle"


def test_a_development_build_or_a_non_flatpak_run_never_checks(run_check):
    assert run_check("new", local=None)[0].state == "idle"
    u = Updater(None, lambda: None, local="0.2.2")
    assert not u.enabled


class FakeBus:
    """Stands in for the session bus and the Flatpak update portal."""

    def __init__(self, fail_create=None, fail_update=None, *, defer=False):
        self.fail_create, self.fail_update = fail_create, fail_update
        self.defer = defer
        self.calls, self.callback, self.unsubscribed = [], None, False
        self.pending = []

    def call(self, _name, _path, _iface, method, _params, _reply, _flags, _timeout, _cancel, callback):
        self.calls.append(method)
        if callback:
            if self.defer:
                self.pending.append((callback, method))
            else:
                callback(self, method)

    def flush(self):
        while self.pending:
            callback, method = self.pending.pop(0)
            callback(self, method)

    def call_finish(self, result):
        if result == "CreateUpdateMonitor":
            if self.fail_create:
                raise GLib.Error(self.fail_create)
            return GLib.Variant("(o)", ("/org/freedesktop/portal/Flatpak/update_monitor/1/2",))
        if result == "Update" and self.fail_update:
            raise GLib.Error(self.fail_update)

    def signal_subscribe(self, _s, _i, _name, _path, _a, _f, callback):
        self.callback = callback
        return 7

    def signal_unsubscribe(self, _ident):
        self.unsubscribed = True

    def emit(self, **info):
        self.callback(
            None,
            None,
            None,
            None,
            "Progress",
            GLib.Variant(
                "(a{sv})", ({k: GLib.Variant("u" if isinstance(v, int) else "s", v) for k, v in info.items()},)
            ),
        )


def make(bus):
    states = []
    u = Updater("com.example.App", lambda: states.append(u.state), local="0.2.2", bus_factory=lambda: bus)
    u.state, u.remote = "available", "0.3.0"
    return u, states


def test_a_successful_update():
    bus = FakeBus()
    u, states = make(bus)
    u.install()
    bus.emit(op=0, n_ops=1, progress=40, status=0)
    assert (u.state, u.progress) == ("updating", 40)
    bus.emit(op=0, n_ops=1, progress=100, status=2)
    assert u.state == "done"
    assert bus.calls == ["CreateUpdateMonitor", "Update", "Close"]
    assert bus.unsubscribed


def test_the_repository_does_not_have_the_release_yet():
    bus = FakeBus()
    u, _ = make(bus)
    u.install()
    bus.emit(status=1)
    assert u.state == "empty"
    u.install()  # "try again" is allowed
    assert u.state == "updating"


def test_a_failed_update_keeps_the_portals_message():
    bus = FakeBus()
    u, _ = make(bus)
    u.install()
    bus.emit(status=3, error_message="Disk is full")
    assert (u.state, u.error) == ("failed", "Disk is full")


def test_new_permissions_mean_the_portal_refuses():
    bus = FakeBus(fail_update="org.freedesktop.DBus.Error.NotSupported: new permissions")
    u, _ = make(bus)
    u.install()
    assert u.state == "failed"
    assert "NotSupported" in u.error
    assert u.manual_command == "flatpak update --user com.example.App"


def test_no_portal_fails_cleanly():
    bus = FakeBus(fail_create="no such service")
    u, _ = make(bus)
    u.install()
    assert (u.state, u.error) == ("failed", "no such service")


def test_install_does_nothing_unless_an_update_is_available():
    bus = FakeBus()
    u, _ = make(bus)
    u.state = "idle"
    u.install()
    assert (u.state, bus.calls) == ("idle", [])
    u.state = "updating"
    u.install()
    assert bus.calls == []


def test_install_uses_async_bus_get_when_no_bus_factory_is_given(monkeypatch):
    from gi.repository import Gio

    bus = FakeBus(defer=True)
    pending_bus = []

    def fake_bus_get(bus_type, _cancellable, callback):
        assert bus_type == Gio.BusType.SESSION
        pending_bus.append(callback)

    monkeypatch.setattr(Gio, "bus_get", fake_bus_get)
    monkeypatch.setattr(Gio, "bus_get_finish", lambda _res: bus)
    monkeypatch.setattr(Gio, "bus_get_sync", lambda *_args: (_ for _ in ()).throw(AssertionError("sync bus_get")))

    states = []
    u = Updater("com.example.App", lambda: states.append(u.state), local="0.2.2")
    u.state, u.remote = "available", "0.3.0"

    u.install()
    # Second click while Gio.bus_get is still in flight is ignored.
    u.install()

    assert u.state == "updating"
    assert len(pending_bus) == 1
    assert bus.calls == []

    pending_bus[0](None, "bus-ready")
    assert bus.calls == ["CreateUpdateMonitor"]
    bus.flush()
    assert bus.calls == ["CreateUpdateMonitor", "Update"]
    bus.emit(status=2)
    assert u.state == "done"
    assert bus.calls == ["CreateUpdateMonitor", "Update", "Close"]


def test_async_bus_get_error_fails_cleanly(monkeypatch):
    from gi.repository import Gio

    def fake_bus_get(_bus_type, _cancellable, callback):
        callback(None, "bus-error")

    def fake_bus_get_finish(_res):
        raise GLib.Error("no session bus")

    monkeypatch.setattr(Gio, "bus_get", fake_bus_get)
    monkeypatch.setattr(Gio, "bus_get_finish", fake_bus_get_finish)

    u = Updater("com.example.App", lambda: None, local="0.2.2")
    u.state, u.remote = "available", "0.3.0"
    u.install()

    assert (u.state, u.error) == ("failed", "no session bus")


def test_the_restart_waits_for_this_instance_then_starts_the_newest_version():
    argv = Updater("x.Y", lambda: None, local="1.0.0").restart_command()

    assert argv[:4] == ["flatpak-spawn", "--latest-version", "sh", "-c"]
    assert "NameHasOwner x.Y" in argv[4]
    assert argv[4].endswith("exec bfme-installer")


def test_the_restart_script_starts_the_app_once_the_name_is_free(tmp_path, monkeypatch):
    # A fake gdbus that says the name is taken twice, then free, and a fake app that records it ran.
    calls = tmp_path / "calls"
    (tmp_path / "gdbus").write_text(f"""#!/bin/sh
echo x >> {calls}
[ $(wc -l < {calls}) -le 2 ] && echo '(true,)' || echo '(false,)'
""")
    (tmp_path / "app").write_text(f"#!/bin/sh\necho started > {tmp_path}/started\n")

    for name in ("gdbus", "app"):
        (tmp_path / name).chmod(0o755)

    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    script = Updater("x.Y", lambda: None, local="1.0.0").restart_command(command="app")[4]

    assert os.system(f"sh -c '{script}'") == 0
    assert (tmp_path / "started").read_text() == "started\n"
    assert calls.read_text().count("x") == 3
