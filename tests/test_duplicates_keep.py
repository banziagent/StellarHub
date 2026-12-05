"""Duplicates (round 6, #35): what can lose data or show stale data.

- The copy the user keeps is checked again right before each other copy goes (still there, another file, same
  content); if it is not, nothing of that group is deleted.
- While a group's copies are being sent away, the copy kept can't be changed, and the clean uses the copy that was
  kept when it began (a click meanwhile used to make the next clean send the last copy away too).
- An Undo that brings a file back from the Recycle Bin puts it back in the scan (sizes, Largest, a new search).
- Taking a file out of the scan finds it by its path (it compared the path of every file of the scan each time).
Temp folders only; the Recycle Bin is a fake one (nothing is sent to the real one)."""
import json
import os
import shutil
import struct
import tempfile
import time
import unittest
from unittest import mock

from stellarhub.engine import storage
from tests.test_storage_rest import Job, write
from tests.test_ui_runtime import block, node, read


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


class KeepChecked(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_keep_")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.gone = []

        def shell_delete(path, undo):
            self.gone.append(path)
            os.remove(path)
            return True
        for p in (mock.patch.object(storage, "_protected", return_value=None),
                  mock.patch.object(storage, "can_recycle", return_value=(True, "")),
                  mock.patch.object(storage, "_shell_delete", side_effect=shell_delete)):
            p.start()
            self.addCleanup(p.stop)
        storage._HASHES.clear()
        self.keep, self.copy = os.path.join(self.d, "a", "x.bin"), os.path.join(self.d, "b", "x.bin")
        data = os.urandom(300 * 1024)
        put(self.keep, data)
        put(self.copy, data)

    def test_the_same_content_goes(self):
        r = storage.trash_copy(self.copy, self.keep)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.gone, [self.copy])
        self.assertTrue(os.path.exists(self.keep))

    def test_the_kept_copy_gone_deletes_nothing(self):
        os.remove(self.keep)
        r = storage.trash_copy(self.copy, self.keep)
        self.assertFalse(r["ok"])
        self.assertTrue(r["keepGone"])
        self.assertEqual(self.gone, [])
        self.assertTrue(os.path.exists(self.copy), "the last copy on disk stays")

    def test_the_kept_copy_edited_deletes_nothing(self):
        with open(self.keep, "r+b") as fh:       # same size, other content
            fh.seek(200 * 1024)
            fh.write(b"edited")
        r = storage.trash_copy(self.copy, self.keep)
        self.assertFalse(r["ok"])
        self.assertEqual(self.gone, [])

    def test_a_remembered_hash_is_not_trusted_after_an_edit(self):
        self.assertTrue(storage.trash_copy(self.copy, self.keep)["ok"])      # hashes now remembered
        shutil.copyfile(self.keep, self.copy)
        with open(self.keep, "r+b") as fh:
            fh.write(b"Z")
        self.gone.clear()
        self.assertFalse(storage.trash_copy(self.copy, self.keep)["ok"])
        self.assertEqual(self.gone, [])

    def test_the_same_file_under_two_names_is_not_a_copy(self):
        os.remove(self.copy)
        os.link(self.keep, self.copy)
        r = storage.trash_copy(self.copy, self.keep)
        self.assertFalse(r["ok"])
        self.assertTrue(r["keepGone"])
        self.assertEqual(self.gone, [])
        self.assertFalse(storage.trash_copy(self.keep, self.keep)["ok"])
        self.assertEqual(self.gone, [])

    def test_the_page_can_call_it(self):
        self.assertIn("trash_copy", storage.EXPORTS)


CLEAN_STAGE = r"""
const out = x => console.log(JSON.stringify(x));
const calls = []; let clicked = null; let handler = null; const ST = { real: true };
const T = (s, v) => s; const fmtB = b => b + ' B'; const ic = () => '';
const $ = () => null; const $$ = () => []; const anim = () => ({ finished: Promise.resolve() }); const EASE = {};
const updDups = () => {}; const ID = 'storage';
const SH = { toast() {}, logActivity() {}, sound() {},
  engine: async (mod, fn, ...args) => { calls.push([fn, ...args]);
    if (clicked) { const f = clicked; clicked = null; f(); }       // the user picks another copy while the first one goes
    return fn === 'can_delete' ? { ok: true } : { ok: true, size: 1 }; } };
const el = { dataset: {}, addEventListener: (t, fn) => { handler = fn; } };
"""


class CleanRace(unittest.TestCase):
    def run_clean(self):
        src = read("js", "modules", "storage.js")
        src = src.replace("\r\n", "\n")
        code = CLEAN_STAGE + "let DUPS = [];\n" + block(src, "async function toTrash(path, permanent) {", "\n}\n")
        if "async function toTrashCopy(" in src:
            code += block(src, "async function toTrashCopy(", "\n}\n")
        code += block(src, "function bindDups(el) {", "\n}\n") + block(src, "async function cleanGroups(groups, el) {", "\n}\n")
        code += block(src, "const copyPath =", ";\n") + block(src, "const dupPaths =", ";\n") + "function finishGroup(d) { d.done = true; }\n"
        code += r"""
const d = { id: 0, name: 'x.bin', size: 1, keep: 0, done: false, copies: [['C:\\a', '', 'C:\\a\\x.bin'], ['C:\\b', '', 'C:\\b\\x.bin'], ['C:\\c', '', 'C:\\c\\x.bin']] };
DUPS = [d]; bindDups(el);
const pick = j => handler({ target: { closest: s => s === '[data-dk]' ? { dataset: { dk: '0:' + j } } : null } });
clicked = () => pick(1);
(async () => {
  await cleanGroups([d], el);
  const sent = calls.filter(c => c[0] === 'trash' || c[0] === 'trash_copy');
  out({ keep: d.keep, sent: sent.map(c => c[1]), keeps: sent.map(c => c[0] === 'trash_copy' ? c[2] : null), done: d.done });
})();
"""
        return node(code)

    def test_the_kept_copy_stays_while_the_others_go(self):
        r = self.run_clean()
        self.assertEqual(r["sent"], ["C:\\b\\x.bin", "C:\\c\\x.bin"])
        self.assertEqual(r["keeps"], ["C:\\a\\x.bin", "C:\\a\\x.bin"], "each copy goes only after the kept one is checked")
        self.assertEqual(r["keep"], 0, "the pick can't move to a copy that is on its way to the Recycle Bin")
        self.assertTrue(r["done"])


if __name__ == "__main__":
    unittest.main()
