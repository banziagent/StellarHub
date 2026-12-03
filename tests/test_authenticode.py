"""Signatures read inside the process (engine/authenticode.py) give what Get-AuthenticodeSignature gives: a signed
file and its signer, a changed copy (HashMismatch, same signer), a Windows file signed through a catalog, files that
can't carry a signature, files that can't be opened; several at once give the same; the Auto-starts check uses it
and falls back to PowerShell when it can't, each PowerShell batch keeping only its own files."""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from stellarhub.engine import authenticode, privacy


def _read(p):
    with open(p, "rb") as fh:
        return fh.read()


def _signed_pe():
    """A PE file with an embedded signature that this machine trusts (Python's own DLL), or None."""
    for name in ("python3.dll", "python.exe", f"python{sys.version_info[0]}{sys.version_info[1]}.dll"):
        p = os.path.join(sys.base_prefix, name)
        if os.path.isfile(p) and authenticode.check(p)["st"] == "Valid":
            return p
    return None


@unittest.skipUnless(os.name == "nt", "Windows signatures")
class InProcess(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_sig_")
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def put(self, name, data):
        p = os.path.join(self.d, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def test_signed_changed_and_unsigned_files(self):
        src = _signed_pe()
        if not src:
            self.skipTest("no signed Python DLL here")
        good = authenticode.check(src)
        self.assertTrue(good["signer"])
        raw = bytearray(_read(src))
        copy = self.put("copy" + os.path.splitext(src)[1], bytes(raw))
        raw[len(raw) // 2] ^= 0xFF
        bad = self.put("bad" + os.path.splitext(src)[1], bytes(raw))
        self.assertEqual(authenticode.check(copy), good)
        self.assertEqual(authenticode.check(bad), {"st": "HashMismatch", "signer": good["signer"]})
        self.assertEqual(authenticode.check(self.put("s.ps1", b"Write-Output 1\n")), {"st": "NotSigned", "signer": ""})
        for name, data in (("t.txt", b"hi"), ("x.bat", b"@echo off\n"), ("empty.exe", b""), ("fake.dll", b"MZ" + b"\0" * 900)):
            self.assertEqual(authenticode.check(self.put(name, data)), {"st": "UnknownError", "signer": ""}, name)
        self.assertEqual(authenticode.check(os.path.join(self.d, "gone.exe")), {"st": "", "signer": ""})
        self.assertEqual(authenticode.check(self.d), {"st": "", "signer": ""})     # a folder
        files = [src, copy, bad, os.path.join(self.d, "s.ps1"), os.path.join(self.d, "t.txt")]
        self.assertEqual(authenticode.check_many(files, workers=4), {f: authenticode.check(f) for f in files})

    def test_a_windows_file_signed_through_a_catalog(self):
        cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
        r = authenticode.check(cmd)
        self.assertEqual(r["st"], "Valid")
        self.assertIn("Microsoft", r["signer"])

    def test_the_same_as_get_authenticodesignature(self):
        src = _signed_pe()
        sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        files = [f for f in (src, os.path.join(sysdir, "cmd.exe"), os.path.join(sysdir, "notepad.exe"),
                             self.put("s.ps1", b"1\n"), self.put("t.txt", b"x")) if f and os.path.isfile(f)]
        if src:
            raw = bytearray(_read(src))
            raw[len(raw) // 2] ^= 0xFF
            files.append(self.put("bad.dll", bytes(raw)))
        ps = "; ".join("$s = Get-AuthenticodeSignature -LiteralPath '%s' -ErrorAction SilentlyContinue; "
                       "Write-Output ([string]$s.Status + '|' + $(if ($s.SignerCertificate) { $s.SignerCertificate.GetNameInfo(0, $false) } else { '' }))"
                       % f.replace("'", "''") for f in files)
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                               text=True, timeout=120, creationflags=0x08000000)
        except (OSError, subprocess.TimeoutExpired):
            self.skipTest("no PowerShell")
        lines = r.stdout.strip().splitlines()
        self.assertEqual(len(lines), len(files), r.stderr)
        for f, line in zip(files, lines):
            st, signer = line.split("|", 1)
            self.assertEqual(authenticode.check(f), {"st": st, "signer": signer}, f)


class AutoStarts(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="sh_sigc_")
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        p = mock.patch.object(privacy, "_sig_cache_file", return_value=os.path.join(self.d, "signatures.json"))
        p.start()
        self.addCleanup(p.stop)
        self.files = []
        for i in range(250):
            f = os.path.join(self.d, f"f{i}.exe")
            with open(f, "wb") as fh:
                fh.write(b"x")
            self.files.append(f)

    def test_read_in_process_then_cached(self):
        fake = {f: {"st": "Valid", "signer": "Me"} for f in self.files}
        with mock.patch.object(authenticode, "check_many", return_value=fake) as cm, \
                mock.patch.object(privacy, "ps_json", side_effect=AssertionError("no PowerShell")):
            got = privacy._signatures(self.files)
            self.assertEqual(got, fake)
            self.assertEqual(cm.call_count, 1)
            self.assertEqual(privacy._signatures(self.files), fake)        # from the cache: not asked again
            self.assertEqual(cm.call_count, 1)

    def test_powershell_when_the_api_fails_each_batch_its_own_files(self):
        calls = []

        def ps_json(script, timeout=None, as_list=False):
            path = script.split("-LiteralPath '", 1)[1].split("' -Encoding", 1)[0].replace("''", "'")
            with open(path, encoding="utf-8") as fh:
                chunk = fh.read().split("\n")
            calls.append(len(chunk))
            return [{"p": f, "s": "NotSigned", "c": ""} for f in chunk]

        with mock.patch.object(authenticode, "check_many", side_effect=OSError("no wintrust")), \
                mock.patch.object(privacy, "ps_json", side_effect=ps_json):
            got = privacy._signatures(self.files)
        self.assertEqual(sorted(calls), [10, 120, 120])
        self.assertEqual(got, {f: {"st": "NotSigned", "signer": ""} for f in self.files})


if __name__ == "__main__":
    unittest.main()
