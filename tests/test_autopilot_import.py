"""Scheduled Tasks after Settings > Import (round 6, #38): the module, opened before the import, kept its own copy of the
routines, and its next save (any edit) wrote that old list over the imported routines. It reads them again now."""
import unittest

from tests.test_round10d import node
from tests.test_ui_dialogs import js_function, read

AP_STAGE = r"""
const state = { settings: { autopilotSchema: 2, autopilotRoutines: [{ id: 'mine', name: 'Mine', triggers: [], conds: [], acts: [] }] } };
const saved = []; const handlers = {};
const SH = { setSetting: (k, v) => { state.settings[k] = v; saved.push([k, JSON.parse(JSON.stringify(v))]); },
  on: (n, f) => { handlers[n] = f; }, engine: async () => {} };
const REAL = false; let engLog = null; const AFTERD = {}, NOTD = {}, OLD_OPT = {};
const clone = x => JSON.parse(JSON.stringify(x));
let rEl = null, cEl = null; const drawRoutines = () => {}, drawCal = () => {};
let R = null, LOG = null, NT = null, sel = null;
"""


class SchedulerReadsImportedRoutines(unittest.TestCase):
    def test_the_next_save_keeps_the_imported_routines(self):
        src = read("js", "modules", "autopilot.js").replace("\r\n", "\n")
        on = ""
        if "SH.on('settings:imported'" in src:
            i = src.index("SH.on('settings:imported'")
            on = src[i:src.index("\n});\n", i) + 5]
        save = src[src.index("const PEND = new Set();"):src.index("\n};\n", src.index("const save = r =>")) + 4]
        code = AP_STAGE + js_function(src, "ensure") + "\nlet saveT = 0;\n" + save + on + r"""
ensure();                                                      // Scheduled Tasks was opened
const imported = [{ id: 'other', name: 'From the other PC', triggers: [], conds: [], acts: [] }];
state.settings.autopilotRoutines = imported;                   // Settings > Import
if (handlers['settings:imported']) handlers['settings:imported']({ keys: ['autopilotRoutines'] });
R[0].name = 'edited'; save(R[0]);                              // any edit afterwards
await new Promise(r => setTimeout(r, 400));
console.log(JSON.stringify(saved.filter(s => s[0] === 'autopilotRoutines').pop()[1].map(r => r.id)));
"""
        self.assertEqual(node(self, code), ["other"])


if __name__ == "__main__":
    unittest.main()
