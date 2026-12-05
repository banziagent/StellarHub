"""pythonnet's loader reads its C declarations prebuilt (stellarhub/clrffi.py, stellarhub/_clr_ffi.py) instead of parsing
them with pycparser at every start, and parses them as before whenever the prebuilt ones are not exactly the same. The
imports run in child processes: the test process may have loaded clr_loader already."""
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def child(code, timeout=120):
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\n" % ROOT + code],
                       capture_output=True, text=True, timeout=timeout, cwd=ROOT)
    if r.returncode != 0:
        raise AssertionError(r.stdout + r.stderr)
    return json.loads(r.stdout.strip().splitlines()[-1])


class Prebuilt(unittest.TestCase):
    def test_made_from_the_declarations_of_the_clr_loader_that_ships(self):
        got = child("from stellarhub import clrffi, _clr_ffi\n"
                    "import json; print(json.dumps([clrffi.digest(clrffi.declarations()), _clr_ffi.SOURCE_SHA256]))")
        self.assertEqual(got[0], got[1], "clr_loader's declarations changed: run tools/make_clr_ffi.py")

    def test_the_same_types_as_a_parse(self):
        got = child(
            "import cffi, json\n"
            "from stellarhub import clrffi, _clr_ffi\n"
            "parsed = cffi.FFI()\n"
            "[parsed.cdef(d) for d in clrffi.declarations()]\n"
            "pre = _clr_ffi.build()\n"
            "def one(f, n):\n"
            "    t = f.typeof(n)\n"
            "    if t.kind != 'struct':\n"
            "        return f.getctype(t)\n"
            "    try:\n"  # a typedef'd struct is named by its tag in the prebuilt form: compare what it holds
            "        return ['struct', f.sizeof(t), [(k, f.getctype(x.type), x.offset) for k, x in t.fields]]\n"
            "    except Exception:\n"
            "        return ['struct', 'opaque']\n"
            "def view(f):\n"
            "    t = f.list_types()\n"
            "    return [sorted(x) for x in t], {n: one(f, n) for n in t[0]}\n"
            "import clr_loader.ffi as m, os\n"
            "dll = os.path.join(os.path.dirname(m.__file__), 'dlls', 'amd64', 'ClrLoader.dll')\n"
            "fns = ['pyclr_initialize', 'pyclr_create_appdomain', 'pyclr_get_function', 'pyclr_close_appdomain', 'pyclr_finalize']\n"
            "sig = lambda f: {n: f.getctype(f.typeof(getattr(f.dlopen(dll), n))) for n in fns}\n"
            "print(json.dumps([view(parsed), view(pre), sig(parsed), sig(pre)]))")
        self.assertEqual(got[0], got[1])
        self.assertEqual(got[2], got[3])
        self.assertIn("entry_point", got[0][1])


class Install(unittest.TestCase):
    def test_pythonnet_loads_without_pycparser(self):
        got = child("from stellarhub import clrffi\n"
                    "clrffi.install()\n"
                    "import clr\n"
                    "clr.AddReference('System')\n"
                    "from System import Environment\n"
                    "import json, clr_loader.ffi as m\n"
                    "print(json.dumps([str(Environment.Version), clrffi.used['prebuilt'], 'pycparser' in sys.modules,\n"
                    "                  type(m.ffi).__name__, callable(m.load_netfx)]))")
        self.assertTrue(got[0].startswith("4."), got)  # .NET Framework 4.x
        self.assertEqual(got[1:], [True, False, "LazyFFI", True])

    def test_declarations_that_differ_are_parsed_as_before(self):
        got = child("from stellarhub import clrffi, _clr_ffi\n"
                    "_clr_ffi.SOURCE_SHA256 = '0' * 64\n"
                    "clrffi.install()\n"
                    "import clr\n"
                    "import json\n"
                    "print(json.dumps([clrffi.used['prebuilt'], 'pycparser' in sys.modules]))")
        self.assertEqual(got, [False, True])

    def test_a_clr_loader_that_fails_with_the_stand_in_gets_the_usual_import(self):
        got = child("from stellarhub import clrffi\n"
                    "def boom(self, *a, **k): raise RuntimeError('odd')\n"
                    "clrffi.LazyFFI.__init__ = boom\n"
                    "clrffi.install()\n"
                    "import clr_loader.ffi as m, cffi, json\n"
                    "print(json.dumps([type(m.ffi) is cffi.FFI, m.__builtins__ is __builtins__ or m.__builtins__ is sys.modules['builtins']]))")
        self.assertEqual(got, [True, True])

    def test_too_late_changes_nothing(self):
        got = child("import clr_loader.ffi, json\n"
                    "from stellarhub import clrffi\n"
                    "print(json.dumps([clrffi.install(), type(clr_loader.ffi.ffi).__name__]))")
        self.assertEqual(got, [False, "FFI"])


if __name__ == "__main__":
    unittest.main()
