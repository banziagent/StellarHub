"""A test copy (STELLARHUB_ISOLATED=1) keeps its caches in its own data folder (pendientes #24).

It used to write C:\\ProgramData\\StellarHub\\pcinfo.json at every start, %LOCALAPPDATA%\\StellarHub\\optimizer\\debloat\\
sizes.json in Optimizer > Debloat, the storage snapshots ("Last scan") and the remover's size cache, and it read (and
rewrote) the user's own Privacy results. The records StellarHub needs to undo a change stay where they were."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from stellarhub import paths
from tests import windows_only

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROBE = r"""
import json, os
from stellarhub.engine import system, debloat, privacy, storage, secstatus
from stellarhub.engine.removal import paths as rpaths
print(json.dumps({
    "pcinfo": system._CACHE,
    "debloat_sizes": debloat._size_cache_path(),
    "privacy_cache": privacy._cache_file(),
    "privacy_hashes": privacy._dpath("hashes.json"),
    "privacy_updates": privacy._dpath(f"updates-{privacy._user_tag()}.json"),
    "warm_updates": secstatus.updates_cache_path(),
    "storage": storage.DATA,
    "remover_sizes": rpaths.data_path("cache", "sizes.json", make=False),
    "privacy_changes": os.path.join(privacy.DATA, "changes"),
    "remover_quarantine": rpaths.data_path("quarantine", make=False),
}))
"""


def _probe(env):
    out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout.strip().splitlines()[-1])


def _inside(p, root):
    return os.path.normcase(os.path.abspath(p)).startswith(os.path.normcase(os.path.abspath(root)) + os.sep)


class IsolatedCopyCaches(unittest.TestCase):
    @windows_only   # Debloat, Privacy, Protection and the remover: Windows only; their folders are Windows'
    def test_caches_go_to_the_copys_data_folder(self):
        data = tempfile.mkdtemp()
        env = dict(os.environ, STELLARHUB_ISOLATED="1", STELLARHUB_PORTABLE="1", STELLARHUB_PORTABLE_DATA=data)
        got = _probe(env)
        for k in ("pcinfo", "debloat_sizes", "privacy_cache", "privacy_hashes", "storage", "remover_sizes"):
            self.assertTrue(_inside(got[k], data), f"{k}: {got[k]} is outside {data}")
        # the warm-up a minute after the start refreshes the file Protection reads, the copy's own
        self.assertEqual(os.path.normcase(got["warm_updates"]), os.path.normcase(got["privacy_updates"]))
        # what undoes a change is not a cache: it stays where the user's StellarHub looks for it
        self.assertFalse(_inside(got["privacy_changes"], data))
        self.assertFalse(_inside(got["remover_quarantine"], data))

    @windows_only
    def test_a_real_copy_keeps_its_places(self):
        env = {k: v for k, v in os.environ.items() if k != "STELLARHUB_ISOLATED"}
        got = _probe(env)
        pd = os.environ.get("ProgramData", r"C:\ProgramData")
        self.assertEqual(os.path.normcase(got["pcinfo"]), os.path.normcase(os.path.join(pd, "StellarHub", "pcinfo.json")))
        local = os.environ["LOCALAPPDATA"]
        self.assertEqual(os.path.normcase(got["debloat_sizes"]),
                         os.path.normcase(os.path.join(local, "StellarHub", "optimizer", "debloat", "sizes.json")))
        self.assertEqual(os.path.normcase(got["storage"]), os.path.normcase(os.path.join(local, "StellarHub", "storage")))
        self.assertTrue(_inside(got["privacy_cache"], os.path.join(local, "StellarHub", "privacy")))
        self.assertTrue(_inside(got["remover_sizes"], os.environ["STELLARHUB_DATA"]))

    def test_isolated_cache_is_none_outside_a_test_copy(self):
        with mock.patch.dict(os.environ, {"STELLARHUB_ISOLATED": ""}):
            self.assertIsNone(paths.isolated_cache("x.json"))


if __name__ == "__main__":
    unittest.main()
