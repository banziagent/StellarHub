"""4.0.2: Super Optimizer > Startup also lists what starts by other ways than Task Manager shows.

Many programs start with Windows even with their Run entry off: through their own automatic service (Kaspersky's
VPN and Password Manager, NVIDIA, ASUS) or a scheduled task at sign-in (OneDrive, someone's own scripts). The list
shows programs' tasks and services, one row each; Windows' own stay out (a script host task stays: it is usually the
user's own script); security software and anti-cheats are locked with the reason."""
import os
import unittest
from unittest import mock

from stellarhub.engine import optimizer

WIN = os.environ.get("SystemRoot") or r"C:\Windows"


class J:
    def progress(self, *a):
        pass


def entry(kind, key, name, exe, enabled=True, locked=False):
    return {"id": f"{kind}|{key}", "type": kind, "name": name, "command": exe, "exe": exe, "enabled": enabled,
            "where": "Scheduled task" if kind == "task" else "Automatic service", "company": "", "missing": False,
            "locked": locked}


ENTRIES = [
    entry("run", r"HKCU|0|Steam", "Steam", r"C:\Program Files (x86)\Steam\steam.exe", enabled=False),
    entry("task", r"\Directorio Supercias", "Directorio Supercias", os.path.join(WIN, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")),
    entry("task", r"\ASUS\ArmourySocketServer", "ArmourySocketServer", r"C:\Program Files\ASUS\ArmouryDevice\asus_framework.exe"),
    entry("task", r"\Agent Activation Runtime\S-1-5-21-1-2-3-500", "S-1-5-21-1-2-3-500", os.path.join(WIN, "System32", "agentactivationruntimestarter.exe")),
    entry("task", r"\Vendor\S-1-5-21-1-2-3-1001", "S-1-5-21-1-2-3-1001", r"C:\Program Files\Vendor\agent.exe"),
    entry("service", "KSDE5.27", "Kaspersky VPN Service 5.27", r"C:\Program Files (x86)\Kaspersky Lab\KSDE\ksde.exe"),
    entry("service", "AVP21.27", "Kaspersky Service 21.27", r"C:\Program Files (x86)\Kaspersky Lab\avp.exe"),
    entry("service", "vgc", "Vanguard", r"C:\Program Files\Riot Vanguard\vgc.exe"),
    entry("service", "NvContainerLocalSystem", "NVIDIA LocalSystem Container", r"C:\Program Files\NVIDIA Corporation\NvContainer\nvcontainer.exe"),
    entry("service", "SomeWinSvc", "Some Windows service", os.path.join(WIN, "System32", "svchost.exe")),
]


class StartupList(unittest.TestCase):
    def rows(self):
        with mock.patch.object(optimizer.startup, "list_entries", return_value=[dict(e) for e in ENTRIES]), \
                mock.patch.object(optimizer, "_packaged_startup", return_value=[]), \
                mock.patch.object(optimizer, "_impacts", return_value={}), \
                mock.patch.object(optimizer, "icon_src", return_value=""), \
                mock.patch.object(optimizer, "_icon_of", return_value=None):
            return {r["id"]: r for r in optimizer.startup_list(J())["items"]}

    def test_tasks_and_services_of_programs_are_listed(self):
        r = self.rows()
        self.assertEqual(r[r"task|\ASUS\ArmourySocketServer"]["origin"], "task")
        self.assertEqual(r["service|KSDE5.27"]["origin"], "service")
        self.assertEqual(r["service|NvContainerLocalSystem"]["name"], "NVIDIA LocalSystem Container")
        self.assertIn("grp|steam.exe", r)   # the Run entries are still there, as before

    def test_a_script_task_stays_but_windows_own_parts_do_not(self):
        r = self.rows()
        self.assertIn(r"task|\Directorio Supercias", r)
        self.assertTrue(r[r"task|\Directorio Supercias"].get("review"))
        self.assertNotIn(r"task|\Agent Activation Runtime\S-1-5-21-1-2-3-500", r)
        self.assertNotIn("service|SomeWinSvc", r)

    def test_a_task_named_after_the_user_shows_its_folder(self):
        self.assertEqual(self.rows()[r"task|\Vendor\S-1-5-21-1-2-3-1001"]["name"], "Vendor")

    def test_security_software_and_anti_cheats_are_locked_with_a_reason(self):
        r = self.rows()
        for key in ("service|AVP21.27", "service|vgc"):
            self.assertTrue(r[key].get("locked"), key)
            self.assertTrue(r[key].get("lockText"), key)
        self.assertFalse(r["service|KSDE5.27"].get("locked"))   # a VPN can be turned off; its own protection may refuse

    def test_changing_one_needs_administrator_mode(self):
        r = self.rows()
        self.assertTrue(r["service|KSDE5.27"]["hklm"])
        self.assertTrue(r[r"task|\ASUS\ArmourySocketServer"]["hklm"])

    def test_the_interface_says_why_a_row_is_locked(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "stellarhub", "ui", "js", "modules", "optimizer.js"), encoding="utf-8") as fh:
            self.assertIn("SH.toast(s.lockText ||", fh.read())


if __name__ == "__main__":
    unittest.main()
