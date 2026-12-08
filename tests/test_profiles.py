"""Profiles (3.0.0, engine/profiles.py): Gaming and Quiet change the power mode, Game Mode, Windows notifications and
close the user's chosen apps; Normal puts back exactly what was there, unless the user changed it meanwhile. Windows is
never touched here: the power mode, the registry values, the processes and their windows are all stand-ins (FakePC),
so these tests are safe on a real PC. Covered: apply then restore, a change made meanwhile wins, a crash mid-apply undone
at the next start, the RunOnce safety net and `--restore-profile`, the denylist and the user's-own-processes rule even
for a hand-edited settings file, no app ever terminated (windowed or in the tray), reopen skipped when elevated, the shared
notification hold with Scheduled Tasks' mute (both orders), AC/DC re-apply, a non-Balanced plan, a power mode or a
notification switch Windows refuses, the same profile twice, and Gaming -> Quiet through Normal."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from stellarhub import settings
from stellarhub.engine import autopilot, profiles

BEST, EFF, BAL = profiles.POWER_GUID["best"], profiles.POWER_GUID["efficiency"], "00000000-0000-0000-0000-000000000000"


class Proc:
    """A process: 'closes' (ends on WM_CLOSE), 'prompt' (asks to save: its window stays), 'tray' (no window; ends on
    terminate), 'stubborn' (no window; terminate does nothing)."""
    _next = [5000]

    def __init__(self, pc, name, kind="closes", path=None, mine=True):
        self._next[0] += 1
        self.pid, self.pc, self.kind, self.mine = self._next[0], pc, kind, mine
        self.info = {"name": name, "pid": self.pid}
        self.path = path or os.path.join(pc.root, name)
        self.alive, self.terminated = True, False
        self.window = kind in ("closes", "prompt")

    def is_running(self):
        return self.alive

    def status(self):
        return "running"

    def exe(self):
        return self.path

    def terminate(self):
        self.terminated = True
        if self.kind == "tray":
            self.alive = False

    def memory_info(self):
        return mock.Mock(rss=100 * 1024 * 1024)


class FakePC:
    """Everything profiles.py reads or changes, in memory."""

    def __init__(self, test, cfg=None, plan_balanced=True, src="ac", toast=1, game_mode=0, elevated=False):
        self.root = tempfile.mkdtemp()
        test.addCleanup(shutil.rmtree, self.root, True)
        self.overlay = {"ac": BAL, "dc": BAL}
        self.src, self.balanced, self.toast, self.gm, self.elevated = src, plan_balanced, toast, game_mode, elevated
        self.runonce, self.procs, self.opened, self.sheets, self.events = None, [], [], [], []
        self.cfg = settings.profiles_config({"profiles": cfg or {}})
        self.fail_overlay = self.fail_toast = False
        p = mock.patch.object
        os.makedirs(os.path.join(self.root, "data"))
        patches = [
            p(profiles, "_dir", lambda: os.path.join(self.root, "data", "profiles")),
            p(profiles, "_cur", None), p(profiles, "_hooks", {"emit": lambda ev, d: self.events.append(d["active"]),
                                                              "open_sheet": self.sheets.append}),
            p(profiles, "_note", [False]),
            p(profiles, "_simulated", lambda: False),
            p(profiles, "_config", lambda: self.cfg),
            p(profiles, "_source", lambda: self.src),
            p(profiles, "_overlay_get", lambda: {"ac": self.overlay["ac"], "dc": self.overlay["dc"], "now": self.overlay[self.src], "src": self.src}),
            p(profiles, "_overlay_set", self._overlay_set),
            p(profiles, "_plan_balanced", lambda: self.balanced),
            p(profiles, "_gm_get", lambda: self.gm),
            p(profiles, "_gm_set", lambda v: setattr(self, "gm", v)),
            p(profiles, "_runonce", lambda on: setattr(self, "runonce", "set" if on else None)),
            p(profiles, "_elevated", lambda: self.elevated),
            p(profiles, "_procs", lambda: [x for x in self.procs if x.alive]),
            p(profiles, "_closable", lambda pr: pr.mine),
            p(profiles, "_windows", lambda: {x.pid: [x.pid * 10] for x in self.procs if x.alive and x.window}),
            p(profiles, "_post_close", self._post_close),
            p(profiles, "_av_exes", lambda: frozenset({"avguard"})),
            p(profiles, "_foreground_full_pid", lambda: None),
            p(profiles, "CLOSE_WAIT", .3),
            # the notification switch: autopilot's real hold (mute.json in a temporary folder) over a fake ToastEnabled
            p(autopilot, "_data_dir", lambda: os.path.join(self.root, "data", "autopilot")),
            p(autopilot, "_toast_get", lambda: self.toast),
            p(autopilot, "_toast_set", self._toast_set),
            p(os, "startfile", self.opened.append, create=True),
        ]
        for x in patches:
            x.start()
            test.addCleanup(x.stop)

    def _overlay_set(self, guid, src=None):
        if self.fail_overlay:
            raise OSError("Windows didn't accept the mode")
        if src is None or src == self.src:
            self.overlay[self.src] = guid
        elif not self.elevated:
            raise PermissionError(src)
        else:
            self.overlay[src] = guid
        return True

    def _toast_set(self, v):
        if self.fail_toast:
            raise OSError("access denied")
        self.toast = v

    def _post_close(self, hwnd):
        for x in self.procs:
            if x.pid * 10 == hwnd and x.kind == "closes":
                x.alive = False

    def app(self, name, kind="closes", **kw):
        pr = Proc(self, name, kind, **kw)
        with open(pr.path, "w") as fh:
            fh.write("exe")
        self.procs.append(pr)
        return pr

    def snapshot(self):
        return {"overlay": dict(self.overlay), "toast": self.toast, "gm": self.gm, "runonce": self.runonce}


def apps(*names):
    return [{"exe": n, "name": n[:-4]} for n in names]


class ApplyAndRestore(unittest.TestCase):
    def test_gaming_then_normal_puts_back_exactly_what_was_there(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe")}})
        pc.app("Discord.exe")
        before = pc.snapshot()
        out = profiles.apply(None, "gaming")
        self.assertEqual(out["active"], "gaming")
        self.assertEqual(pc.overlay["ac"], BEST)
        self.assertEqual((pc.toast, pc.gm, pc.runonce), (0, 1, "set"))
        self.assertEqual(out["closed"], 1)
        self.assertTrue(profiles.calm())
        self.assertEqual(profiles.active(), "gaming")
        self.assertTrue(os.path.exists(profiles._file()))
        back = profiles.apply(None, "normal")
        self.assertEqual(back["active"], "normal")
        self.assertEqual(pc.snapshot(), before)
        self.assertFalse(os.path.exists(profiles._file()))
        self.assertFalse(os.path.exists(autopilot._mute_file()))
        self.assertEqual(len(pc.opened), 1)                           # "Open them again afterwards"
        self.assertFalse(profiles.calm())
        self.assertEqual(pc.events[-1], "normal")

    def test_quiet_sets_best_power_efficiency_and_lighter_effects_only(self):
        pc = FakePC(self)
        before = pc.snapshot()
        profiles.apply(None, "quiet")
        self.assertEqual(pc.overlay["ac"], EFF)
        self.assertEqual((pc.toast, pc.gm, pc.runonce), (1, 0, None))  # notifications and Game Mode unchanged
        self.assertEqual(profiles.state()["lite"], True)
        self.assertFalse(profiles.calm())
        profiles.restore()
        self.assertEqual(pc.snapshot(), before)

    def test_a_change_made_meanwhile_wins(self):
        pc = FakePC(self)
        profiles.apply(None, "gaming")
        pc.overlay["ac"] = EFF            # the user picked another power mode
        pc.toast = 1                      # and turned the notifications back on
        pc.gm = 0                         # and Game Mode off
        profiles.restore()
        self.assertEqual((pc.overlay["ac"], pc.toast, pc.gm), (EFF, 1, 0))

    def test_values_already_as_the_profile_wants_stay_as_they_were(self):
        pc = FakePC(self, toast=0, game_mode=None)
        pc.overlay["ac"] = BEST
        profiles.apply(None, "gaming")
        rec = profiles._read()
        self.assertNotIn("overlay", rec["set"])
        self.assertNotIn("gameMode", rec["set"])
        profiles.restore()
        self.assertEqual((pc.overlay["ac"], pc.toast, pc.gm), (BEST, 0, None))   # notifications were off: stay off

    def test_the_same_profile_twice_changes_nothing_more(self):
        pc = FakePC(self)
        profiles.apply(None, "gaming")
        at = profiles._read()["at"]
        again = profiles.apply(None, "gaming")
        self.assertTrue(again["again"])
        self.assertEqual(profiles._read()["at"], at)
        self.assertEqual(profiles.apply(None, "normal")["active"], "normal")
        self.assertTrue(profiles.apply(None, "normal")["again"])      # Normal twice: nothing to do
        self.assertEqual(pc.overlay["ac"], BAL)

    def test_gaming_to_quiet_goes_through_normal(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe", "Steam.exe")}, "quiet": {"apps": apps("Steam.exe")}})
        pc.app("Discord.exe")
        pc.app("Steam.exe")
        before = pc.snapshot()
        profiles.apply(None, "gaming")
        pc.events.clear()
        out = profiles.apply(None, "quiet")
        self.assertEqual(out["active"], "quiet")
        self.assertIn("restore", [s["k"] for s in out["steps"]])
        self.assertEqual(pc.overlay["ac"], EFF)
        self.assertEqual((pc.toast, pc.gm, pc.runonce), (before["toast"], before["gm"], None))   # Gaming's are undone
        self.assertEqual([os.path.basename(p) for p in pc.opened], ["Discord.exe"])  # Steam: Quiet closes it, not reopened
        rec = profiles._read()
        self.assertEqual(rec["name"], "quiet")
        self.assertEqual(rec["prev"]["overlay"]["ac"], BAL)            # not stacked: Quiet's "before" is Normal's
        profiles.restore()
        self.assertEqual(pc.snapshot(), before)

    def test_unknown_profile(self):
        with self.assertRaises(ValueError):
            profiles.apply(None, "turbo")


class PowerMode(unittest.TestCase):
    def test_another_power_plan_decides(self):
        pc = FakePC(self, plan_balanced=False)
        out = profiles.apply(None, "gaming")
        power = next(s for s in out["steps"] if s["k"] == "power")
        self.assertEqual((power["st"], power.get("why")), ("skip", "plan"))
        self.assertEqual(pc.overlay["ac"], BAL)
        self.assertEqual(pc.toast, 0)                                  # the rest is on

    def test_windows_refuses_the_power_mode(self):
        pc = FakePC(self)
        pc.fail_overlay = True
        out = profiles.apply(None, "gaming")
        self.assertEqual(next(s for s in out["steps"] if s["k"] == "power")["st"], "bad")
        self.assertEqual((pc.toast, pc.gm, out["active"]), (0, 1, "gaming"))
        self.assertIn("Couldn’t change the power mode. The rest is on.", profiles.summary(out))
        pc.fail_overlay = False
        profiles.restore()
        self.assertEqual(pc.overlay["ac"], BAL)

    def test_plugged_in_or_unplugged_while_on(self):
        pc = FakePC(self, src="ac")
        pc.overlay["dc"] = EFF
        profiles.apply(None, "gaming")
        self.assertEqual(pc.overlay, {"ac": BEST, "dc": EFF})
        pc.src = "dc"
        profiles.tick()
        self.assertEqual(pc.overlay, {"ac": BEST, "dc": BEST})         # re-applied for the new source
        profiles.tick()                                                # once per source
        self.assertEqual(profiles._read()["seen"], ["ac", "dc"])
        profiles.restore()                                             # on battery: dc now, ac needs administrator
        self.assertEqual(pc.overlay, {"ac": BEST, "dc": EFF})
        self.assertTrue(os.path.exists(profiles._pending_file()))
        pc.src = "ac"
        profiles.tick()                                                # plugged in again: ac comes back too
        self.assertEqual(pc.overlay, {"ac": BAL, "dc": EFF})
        self.assertFalse(os.path.exists(profiles._pending_file()))

    def test_elevated_restores_the_other_source_at_once(self):
        pc = FakePC(self, src="ac", elevated=True)
        profiles.apply(None, "gaming")
        pc.src = "dc"
        profiles.tick()
        profiles.restore()
        self.assertEqual(pc.overlay, {"ac": BAL, "dc": BAL})


class Notifications(unittest.TestCase):
    def test_windows_refuses_the_notification_switch(self):
        pc = FakePC(self)
        pc.fail_toast = True
        out = profiles.apply(None, "gaming")
        self.assertEqual(next(s for s in out["steps"] if s["k"] == "mute")["st"], "bad")
        self.assertEqual((out["active"], pc.overlay["ac"], pc.gm), ("gaming", BEST, 1))
        pc.fail_toast = False
        profiles.restore()
        self.assertEqual((pc.toast, pc.runonce), (1, None))
        self.assertFalse(os.path.exists(autopilot._mute_file()))

    def test_runonce_safety_net_is_added_and_removed(self):
        pc = FakePC(self)
        profiles.apply(None, "gaming")
        self.assertEqual(pc.runonce, "set")
        profiles.restore()
        self.assertIsNone(pc.runonce)
        profiles.apply(None, "quiet")                                  # Quiet keeps notifications: no safety net
        self.assertIsNone(pc.runonce)

    def test_scheduled_mute_first_then_gaming_ends_during_it(self):
        pc = FakePC(self)
        autopilot._mute(30)
        self.addCleanup(lambda: autopilot._mute_timer and autopilot._mute_timer.cancel())
        self.assertEqual(pc.toast, 0)
        profiles.apply(None, "gaming")
        profiles.restore()
        self.assertEqual(pc.toast, 0)                                  # the mute still holds them
        m = autopilot._load(autopilot._mute_file(), None)
        self.assertEqual(m["prev"], 1)
        with mock.patch.object(autopilot.time, "time", return_value=time.time() + 31 * 60):
            self.assertTrue(autopilot.restore_mute())
        self.assertEqual(pc.toast, 1)

    def test_gaming_first_then_a_scheduled_mute_ends_during_it(self):
        pc = FakePC(self)
        profiles.apply(None, "gaming")
        autopilot._mute(1)
        self.addCleanup(lambda: autopilot._mute_timer and autopilot._mute_timer.cancel())
        with mock.patch.object(autopilot.time, "time", return_value=time.time() + 2 * 60):
            self.assertFalse(autopilot.restore_mute())                 # the profile holds them
        self.assertEqual(pc.toast, 0)
        profiles.restore()
        self.assertEqual(pc.toast, 1)
        self.assertFalse(os.path.exists(autopilot._mute_file()))

    def test_calm_holds_routine_notifications_and_runs(self):
        FakePC(self)
        profiles.apply(None, "gaming")
        said = []
        with mock.patch.object(autopilot, "_settings", return_value={"autopilotNotify": {"when": "always"}}), \
                mock.patch.object(autopilot, "battery_saver", return_value=False), \
                mock.patch.object(autopilot, "fullscreen_state", return_value=0), \
                mock.patch.object(autopilot, "_say_notify", side_effect=lambda *a: said.append(a)):
            autopilot._maybe_notify({"name": "Clean"}, "ok", [])
            self.assertEqual(said, [])                                 # held while calm
            autopilot._maybe_notify({"name": "Clean"}, "bad", [])
            self.assertEqual(len(said), 1)                             # an error still speaks
            profiles.restore()
            autopilot._maybe_notify({"name": "Clean"}, "ok", [])
            self.assertEqual(len(said), 2)
        self.assertFalse(autopilot._profile_calm())


class ClosingApps(unittest.TestCase):
    def test_windowed_app_with_unsaved_work_is_never_terminated(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Word.exe")}})
        w = pc.app("Word.exe", "prompt")
        out = profiles.apply(None, "gaming")
        self.assertTrue(w.alive)
        self.assertFalse(w.terminated)
        self.assertEqual((out["closed"], out["refused"]), (0, ["Word"]))
        self.assertIn("Word didn’t close: it may have unsaved work.", profiles.summary(out))
        self.assertEqual(next(s for s in out["steps"] if s["k"] == "apps")["st"], "warn")

    def test_a_tray_app_is_never_ended(self):
        """#30: an app that hides in the tray when asked to close (Discord, OBS, which may be recording) keeps running
        and is reported as still open in the tray; it is not reopened later (it never closed)."""
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe", "Word.exe", "Notes.exe"), "reopen": True}})
        t = pc.app("Discord.exe", "tray")
        w = pc.app("Word.exe", "prompt")
        n = pc.app("Notes.exe")
        out = profiles.apply(None, "gaming")
        self.assertTrue(t.alive and not t.terminated)
        self.assertFalse(w.terminated)
        self.assertFalse(n.alive)
        self.assertEqual((out["closed"], out["refused"], out["tray"]), (1, ["Word"], ["Discord"]))
        self.assertIn("Discord is still open in the tray.", profiles.summary(out))
        self.assertEqual([c["exe"] for c in profiles._read()["closed"]], ["Notes.exe"])

    def test_no_terminate_anywhere_in_the_engine(self):
        with open(profiles.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn(".terminate(", src)
        self.assertNotIn(".kill(", src)

    def test_denylist_and_own_processes_even_from_a_hand_edited_settings_file(self):
        bad = apps("explorer.exe", "ArmouryCrate.UserSessionHelper.exe", "StellarHub.exe", "avguard.exe", "audiodg.exe",
                   "Other.exe", "Discord.exe")
        bad.append({"exe": r"C:\Windows\System32\cmd.exe", "name": "cmd"})   # a path: not a bare name
        pc = FakePC(self, {"gaming": {"apps": bad}})
        keep = [pc.app(n) for n in ("explorer.exe", "ArmouryCrate.UserSessionHelper.exe", "StellarHub.exe", "avguard.exe",
                                    "audiodg.exe", "cmd.exe")]
        other = pc.app("Other.exe", mine=False)                        # another account's: autopilot._closable says no
        d = pc.app("Discord.exe")
        out = profiles.apply(None, "gaming")
        self.assertEqual(out["closed"], 1)
        self.assertFalse(d.alive)
        self.assertTrue(all(p.alive for p in keep + [other]))

    def test_never_closes_whatever_is_in_full_screen(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Game.exe")}})
        g = pc.app("Game.exe")
        with mock.patch.object(profiles, "_foreground_full_pid", return_value=g.pid):
            out = profiles.apply(None, "gaming")
        self.assertTrue(g.alive)
        self.assertEqual(out["closed"], 0)

    def test_more_than_thirty_apps_are_cut(self):
        many = apps(*[f"App{i}.exe" for i in range(40)])
        self.assertEqual(len(settings.profile_apps(many)), settings.PROFILE_APPS_MAX)
        pc = FakePC(self, {"gaming": {"apps": many}})
        for i in range(40):
            pc.app(f"App{i}.exe")
        out = profiles.apply(None, "gaming")
        self.assertEqual(out["closed"], 30)

    def test_listed_but_not_running_is_silent(self):
        FakePC(self, {"gaming": {"apps": apps("Discord.exe")}})
        out = profiles.apply(None, "gaming")
        self.assertNotIn("apps", [s["k"] for s in out["steps"]])
        self.assertEqual(profiles.summary(out), "Gaming profile on")

    def test_reopen_skipped_when_elevated_or_switched_off(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe")}}, elevated=True)
        pc.app("Discord.exe")
        profiles.apply(None, "gaming")
        profiles.restore()
        self.assertEqual(pc.opened, [])                                # they would start as administrator
        pc.elevated = False
        pc.cfg["gaming"]["reopen"] = False
        pc.app("Discord.exe")
        profiles.apply(None, "gaming")
        profiles.restore()
        self.assertEqual(pc.opened, [])

    def test_reopen_skips_an_app_already_running_again_or_gone(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe", "Steam.exe")}})
        pc.app("Discord.exe")
        st = pc.app("Steam.exe")
        profiles.apply(None, "gaming")
        pc.app("Discord.exe")                                          # the user opened it again meanwhile
        os.remove(st.path)                                             # and uninstalled Steam
        profiles.restore()
        self.assertEqual(pc.opened, [])

    def test_ask_first_when_apps_would_close(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe")}})
        d = pc.app("Discord.exe")
        out = profiles.apply(None, "gaming", True)
        self.assertTrue(out["asked"])
        self.assertEqual(pc.sheets, ["profile:gaming"])
        self.assertEqual((profiles.active(), d.alive, pc.overlay["ac"]), ("normal", True, BAL))
        self.assertEqual(profiles.state(ask=True)["closes"], {"gaming": ["Discord"], "quiet": []})
        out = profiles.apply(None, "gaming")                           # confirmed
        self.assertFalse(d.alive)
        self.assertEqual(profiles.request("normal")["active"], "normal")
        self.assertEqual(profiles.apply(None, "quiet", True)["active"], "quiet")   # nothing to close: no question


class CrashSafety(unittest.TestCase):
    def test_crash_mid_apply_is_undone_at_the_next_start(self):
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe")}})
        pc.app("Discord.exe")
        before = pc.snapshot()

        class Crash(BaseException):
            pass
        with mock.patch.object(profiles, "_close_apps", side_effect=Crash()):
            with self.assertRaises(Crash):
                profiles.apply(None, "gaming")
        self.assertEqual((pc.overlay["ac"], pc.toast, pc.gm), (BEST, 0, 1))   # half on, and the file says so
        self.assertEqual(profiles._read()["name"], "gaming")
        profiles._cur = None                                                   # a new process
        out = profiles.restore_left_over()
        self.assertEqual(out["active"], "normal")
        self.assertEqual(pc.snapshot(), before)
        self.assertEqual(pc.opened, [])                                        # a crash restore reopens nothing
        self.assertTrue(profiles.state(note=True)["leftover"])                 # told once
        self.assertNotIn("leftover", profiles.state(note=True))
        self.assertIsNone(profiles.restore_left_over())                        # nothing left

    def test_crash_before_any_change_restores_nothing(self):
        pc = FakePC(self)
        with mock.patch.object(profiles, "_power_step", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                profiles.apply(None, "gaming")
        profiles._cur = None
        profiles.restore_left_over()
        self.assertEqual(pc.snapshot(), {"overlay": {"ac": BAL, "dc": BAL}, "toast": 1, "gm": 0, "runonce": None})

    def test_an_unreadable_record_is_dropped_and_not_announced(self):
        # active.json cut short by a power loss, or a profile name this version doesn't know (a downgrade): there is
        # nothing to put back; it said "returned to the Normal profile" at every start because the file stayed
        pc = FakePC(self)
        before = pc.snapshot()
        for junk in ("{", '{"name": "turbo", "set": {}, "prev": {}}'):
            os.makedirs(os.path.dirname(profiles._file()), exist_ok=True)
            with open(profiles._file(), "w", encoding="utf-8") as fh:
                fh.write(junk)
            for _ in range(2):
                profiles._cur = None                                   # a new process
                profiles.restore_left_over()
                self.assertFalse(os.path.exists(profiles._file()))
                self.assertNotIn("leftover", profiles.state(note=True))
        self.assertEqual(pc.snapshot(), before)

    def test_a_hold_left_without_its_profile_file_is_released(self):
        pc = FakePC(self)
        profiles.apply(None, "gaming")
        os.remove(profiles._file())                                    # (a crash between two writes)
        profiles._cur = None
        profiles.restore_left_over()
        self.assertEqual((pc.toast, pc.runonce), (1, None))

    def test_restore_from_the_command_line_at_sign_in(self):
        from stellarhub import startup
        pc = FakePC(self)
        before = pc.snapshot()
        profiles.apply(None, "gaming")
        profiles._cur = None
        with mock.patch.object(startup, "log_to_file"):
            self.assertTrue(startup.run_command(["StellarHub.exe", "--restore-profile"]))
        self.assertEqual(pc.snapshot(), before)
        self.assertFalse(profiles._note[0])                            # headless: no window to tell

    def test_a_broken_state_file_is_normal(self):
        FakePC(self)
        os.makedirs(profiles._dir(), exist_ok=True)
        with open(profiles._file(), "w") as fh:
            fh.write("{not json")
        profiles._cur = None
        self.assertEqual(profiles.active(), "normal")
        self.assertEqual(profiles.restore()["active"], "normal")

    def test_quit_and_session_end(self):
        from stellarhub import startup
        pc = FakePC(self, {"gaming": {"apps": apps("Discord.exe")}})
        pc.app("Discord.exe")
        profiles.apply(None, "gaming")

        class A:
            _quitting = False
        with mock.patch.object(autopilot, "stop"):
            startup.session_ending(A(), after=60).cancel()
        self.assertEqual(profiles.active(), "normal")
        self.assertEqual(pc.opened, [])                                # Windows is signing out: nothing reopened


class Simulated(unittest.TestCase):
    def test_a_test_copy_never_touches_windows(self):
        """STELLARHUB_ISOLATED=1: the real wrappers stop before Windows (power mode, registry, notifications, apps)."""
        touched = []
        with mock.patch.object(profiles, "_simulated", return_value=True),                 mock.patch("stellarhub.engine.optimizer.overlay_set", side_effect=lambda *a: touched.append("power")),                 mock.patch.object(autopilot, "notify_hold", side_effect=lambda *a: touched.append("hold")),                 mock.patch.object(autopilot, "notify_release", side_effect=lambda *a: touched.append("release")),                 mock.patch("winreg.CreateKeyEx", side_effect=lambda *a, **k: touched.append("registry")),                 mock.patch.object(profiles, "_post_close", side_effect=lambda *a: touched.append("close")):
            profiles._overlay_set(BEST)
            profiles._gm_set(1)
            profiles._hold()
            profiles._release()
            profiles._runonce(True)
            p = Proc(mock.Mock(root=tempfile.gettempdir()), "x.exe")
            closed, refused, tray = profiles._close_apps([({"exe": "x.exe", "name": "x"}, [p])])
        self.assertEqual(touched, [])
        self.assertEqual((len(closed), refused, tray, p.terminated, p.alive), (1, [], [], False, True))


class Denylist(unittest.TestCase):
    def test_names(self):
        for n in ("explorer.exe", "Explorer.EXE", "ArmouryCrateSE.exe", "LegionSpace.Service.exe", "RtkAudUService64.exe",
                  "stellarhub.exe", "MsMpEng.exe", "", "audiodg"):
            self.assertTrue(profiles.denied(n), n)
        for n in ("Discord.exe", "steam.exe", "chrome.exe", "Spotify.exe"):
            self.assertFalse(profiles.denied(n), n)

    def test_exports_and_jobs(self):
        self.assertEqual(profiles.EXPORTS, {"state", "candidates", "restore"})
        self.assertEqual(profiles.JOBS, {"apply"})


if __name__ == "__main__":
    unittest.main()
