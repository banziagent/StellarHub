"""Optimizer > Registry: the page says where the backup really is (round 6, #39). The user's own keys (HKCU) are kept
in %LOCALAPPDATA%\\StellarHub\\optimizer, only the machine's in ProgramData, and the page always said ProgramData."""
import os
import unittest

from stellarhub.engine.removal.registry import RegRef, V64
from tests import test_undo_safety as U
from tests.test_ui_runtime import block, read

RUN = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"


class BackupFolders(U.Tmp):
    def fix(self, refs):
        return U.RegistryFix.fix(self, [r.to_str() for r in refs])[0]

    def test_the_users_own_keys_are_said_to_be_in_local_app_data(self):
        r = self.fix([RegRef("HKCU", RUN, V64, "Old Tool")])
        self.assertEqual(r["fixed"], 1)
        self.assertEqual([os.path.normcase(f) for f in r["folders"]],
                         [os.path.normcase(os.path.join(self.user, "registry", r["backup"]))])

    def test_both_when_both(self):
        r = self.fix([RegRef("HKLM", RUN, V64, "Machine Tool"), RegRef("HKCU", RUN, V64, "User Tool")])
        self.assertEqual(r["fixed"], 2)
        self.assertEqual(sorted(os.path.normcase(f) for f in r["folders"]),
                         sorted(os.path.normcase(os.path.join(d, "registry", r["backup"])) for d in (self.machine, self.user)))

    def test_the_page_shows_them(self):
        src = read("js", "modules", "optimizer.js")
        self.assertIn("last.regFolders = r.backup ? (r.folders", src)
        said = block(src, "t('The backup of what was fixed is in {path}.'", "})")
        # the folders it went to; the old fixed ProgramData text only when an older engine gave none
        self.assertIn("last.regFolders.length ? last.regFolders.join(', ') : 'ProgramData", said)


if __name__ == "__main__":
    unittest.main()
