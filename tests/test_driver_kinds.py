"""Driver Updater rows (issue #8, the follow-up on 3.0.0): a row whose Windows Update title names no version ended in
"14.5.0.1081 to"; "Another kind" didn't say what would change. Now the row says Windows Update gives no version, and
the chip says what the offer would replace: another provider (Intel's chipset INF in place of Microsoft's pci.inf), or
another kind of driver (the plain AHCI driver in place of Intel RST's iaStorA), with the driver in use named."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from stellarhub.engine import drivers as D
from stellarhub.engine.jobs import Job

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "stellarhub", "ui", "js", "modules", "drivers.js")


def _src():
    with open(JS, encoding="utf-8") as fh:
        return fh.read()


class QuietJob(Job):
    def __init__(self):
        super().__init__("test")

    def _send(self, kind):
        pass


RST = {"id": "d0", "name": "Intel(R) 8 Series/C220 Series SATA AHCI Controller", "cls": "SCSIADAPTER", "provider": "Intel Corporation",
       "version": "14.5.0.1081", "date": "2015-06-03", "hw": "PCI\\VEN_8086&DEV_8C02&SUBSYS_18E7103C&REV_04",
       "instance": "PCI\\VEN_8086&DEV_8C02\\3&1", "inf": "oem7.inf", "service": "iaStorA"}
BRIDGE = {"id": "d1", "name": "PCI-to-PCI Bridge", "cls": "SYSTEM", "provider": "Microsoft", "version": "10.0.22621.4111",
          "date": "2006-06-21", "hw": "PCI\\VEN_8086&DEV_8C10&SUBSYS_18E7103C&REV_D5", "instance": "PCI\\VEN_8086&DEV_8C10\\3&2",
          "inf": "pci.inf", "service": "pci"}
DEVICES = [{"p": True, "n": RST["name"], "c": "SCSIAdapter", "hw": [RST["hw"]], "cid": ["PCI\\VEN_8086&DEV_8C02"]},
           {"p": True, "n": BRIDGE["name"], "c": "System", "hw": [BRIDGE["hw"]], "cid": ["PCI\\VEN_8086&DEV_8C10"]}]
OFFERS = [
    {"id": "u1", "title": "Intel - HDC - Intel(R) 8 Series/C220 Series SATA AHCI Controller - 8C02", "cls": "HDC", "maker": "Intel",
     "model": RST["name"], "hw": "PCI\\VEN_8086&DEV_8C02", "date": "2015-07-13", "mb": .5, "reboot": True, "browse": True},
    {"id": "u2", "title": "INTEL - OtherHardware - Intel(R) 8 Series/C220 Series PCI Express Root Port #1 - 8C10", "cls": "OtherHardware",
     "maker": "INTEL", "model": "Intel(R) 8 Series/C220 Series PCI Express Root Port #1 - 8C10", "hw": "PCI\\VEN_8086&DEV_8C10",
     "date": "2016-03-01", "mb": .1, "reboot": False, "browse": True},
]


class TheDriverInUseIsNamed(unittest.TestCase):
    def test_the_search_keeps_the_inf_and_service_of_the_driver_in_use(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(D, "LAST", os.path.join(tmp, "last.json")), \
                mock.patch.object(D, "_ps_job", return_value=(json.dumps({"u": OFFERS, "d": DEVICES}), "")), \
                mock.patch.object(D, "list_drivers", return_value=[RST, BRIDGE]):
            r = D.search(QuietJob())
        by = {u["id"]: u for u in r["updates"]}
        self.assertEqual((by["u1"]["ver"], by["u1"]["current"]["service"], by["u1"]["current"]["inf"]), ("", "iaStorA", "oem7.inf"))
        self.assertTrue(by["u1"]["classChange"] and by["u2"]["classChange"])
        self.assertEqual(by["u2"]["current"]["inf"], "pci.inf")

    def test_the_inventory_reads_the_service(self):
        self.assertIn("service", D._KEYS)


def _node(expr):
    """Runs drivers.js's own mapUpd, provKey and kindFlag (cut out of the file) in Node with a stand-in t()."""
    src = _src()
    pieces = []
    for pat in (r"const CLS = \{.*?\n\};", r"const clsInfo = .*?;\n", r"const mapUpd = u => \{.*?\n\};", r"const provKey = .*?;\n",
                r"function kindFlag\(u\) \{.*?\n\}"):
        m = re.search(pat, src, re.S)
        assert m, pat
        pieces.append(m.group(0))
    code = ("const t = (s, o = {}) => s.replace(/\\{(\\w+)\\}/g, (m, k) => k in o ? o[k] : m);\n" + "\n".join(pieces) +
            f"\nconst OFFERS = {json.dumps(OFFERS)}; const CUR = {json.dumps({'u1': RST, 'u2': BRIDGE})};\n"
            "const U = OFFERS.map(o => mapUpd({ ...o, ver: '', classChange: true, present: true, current: CUR[o.id] }));\n"
            f"console.log(JSON.stringify({expr}));")
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60, encoding="utf-8")
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class TheChipSaysWhatChanges(unittest.TestCase):
    def test_rst_to_ahci_names_the_driver_in_use(self):
        chip, label, tip = _node("kindFlag(U[0])")
        self.assertEqual(label, "Another kind")
        self.assertIn("Intel Corporation, iaStorA, 14.5.0.1081", tip)
        self.assertIn("standard AHCI driver", tip)
        self.assertIn("even at the same version", tip)

    def test_a_chipset_inf_is_another_provider(self):
        chip, label, tip = _node("kindFlag(U[1])")
        self.assertEqual(label, "Other provider")
        self.assertTrue(tip.startswith("A different provider: INTEL instead of Microsoft."), tip)
        self.assertIn("(Microsoft, pci, 10.0.22621.4111)", tip)

    def test_one_provider_spelled_three_ways(self):
        self.assertEqual(_node("['Intel(R) Corporation', 'Intel Corporation', 'INTEL', 'Intel®'].map(provKey)"), ["intel"] * 4)

    def test_a_row_without_a_version_never_ends_in_to(self):
        src = _src()
        self.assertIn("t('Now {from}; Windows Update doesn’t give the new version', { from: esc(d.version) })", src)
        self.assertIn("u.ver ? t('{from} to {to}', { from: esc(d.version), to: esc(u.ver) })", src)


if __name__ == "__main__":
    unittest.main()
