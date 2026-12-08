"""4.0.0 (macOS and Linux): no new system checks scattered through the code (plan.md, 2.1 principle 4). Outside
stellarhub/platform/, run.py and stellarhub/app.py, nothing may add a `sys.platform` test, an `import winreg` or a use
of `ctypes.windll`: a system difference goes behind an interface of stellarhub/platform (platform.get(...)), the start
may ask platform.OS, and what the interface shows comes from platform/caps.py.

The files that already had them when 4.0.0 began are listed below with how many they had: a file may lose them (as
WP-A and WP-B move code behind the platform layer, lower the number here) but never gain one, and no other file may
start. Only code counts: comments and strings don't. The tests themselves are not checked."""
import io
import os
import re
import tokenize
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# where a system check belongs
ALLOWED_DIRS = ("stellarhub/platform/",)
ALLOWED_FILES = {"run.py", "stellarhub/app.py"}

PATTERNS = {
    "sys.platform": re.compile(r"\bsys\s*\.\s*platform\b"),
    "import winreg": re.compile(r"\bimport\s+winreg\b|\bfrom\s+winreg\s+import\b"),
    "ctypes.windll": re.compile(r"\bwindll\b"),
}

# what each file had when 4.0.0 began (v4-multiplataforma, d151239): {file: {pattern: count}}
BASELINE = {
    "stellarhub/api/main_window.py": {"ctypes.windll": 1},
    "stellarhub/api/widget.py": {"ctypes.windll": 1},
    "stellarhub/autostart.py": {"import winreg": 3},
    "stellarhub/chrome.py": {"ctypes.windll": 2},
    "stellarhub/config.py": {"ctypes.windll": 1},
    "stellarhub/devwatch.py": {"ctypes.windll": 2},
    "stellarhub/elevation.py": {"import winreg": 1, "ctypes.windll": 3},
    "stellarhub/engine/appx.py": {"import winreg": 1},
    "stellarhub/engine/autopilot.py": {"import winreg": 1, "ctypes.windll": 10},
    "stellarhub/engine/backups.py": {"import winreg": 1, "ctypes.windll": 6},
    "stellarhub/engine/debloat.py": {"import winreg": 1, "ctypes.windll": 2},
    "stellarhub/engine/drivers.py": {"import winreg": 2, "ctypes.windll": 2},
    "stellarhub/engine/health.py": {"import winreg": 1, "ctypes.windll": 1},
    "stellarhub/engine/lhm.py": {"import winreg": 1, "ctypes.windll": 1},
    "stellarhub/engine/monitor.py": {"import winreg": 3, "ctypes.windll": 4},
    "stellarhub/engine/optimizer.py": {"import winreg": 1, "ctypes.windll": 13},
    "stellarhub/engine/pcfit.py": {"import winreg": 1},
    "stellarhub/engine/privacy.py": {"import winreg": 1, "ctypes.windll": 2},
    "stellarhub/engine/profiles.py": {"import winreg": 3},
    "stellarhub/engine/ps.py": {"ctypes.windll": 1},
    "stellarhub/engine/removal/cleaner.py": {"ctypes.windll": 2},
    "stellarhub/engine/removal/hunter.py": {"ctypes.windll": 1},
    "stellarhub/engine/removal/icons.py": {"ctypes.windll": 4},
    "stellarhub/engine/removal/index.py": {"import winreg": 1},
    "stellarhub/engine/removal/paths.py": {"ctypes.windll": 6},
    "stellarhub/engine/removal/programs.py": {"import winreg": 1, "ctypes.windll": 3},
    "stellarhub/engine/removal/quarantine.py": {"import winreg": 1, "ctypes.windll": 1},
    "stellarhub/engine/removal/registry.py": {"import winreg": 1},
    "stellarhub/engine/removal/safety.py": {"import winreg": 1, "ctypes.windll": 1},
    "stellarhub/engine/removal/scanner.py": {"ctypes.windll": 1},
    "stellarhub/engine/removal/startup.py": {"import winreg": 1, "ctypes.windll": 1},
    "stellarhub/engine/removal/system.py": {"import winreg": 1, "ctypes.windll": 3},
    "stellarhub/engine/removal/uninstaller.py": {"ctypes.windll": 3},
    "stellarhub/engine/remover.py": {"import winreg": 1, "ctypes.windll": 3},
    "stellarhub/engine/secstatus.py": {"import winreg": 2, "ctypes.windll": 5},
    "stellarhub/engine/selfupdate.py": {"import winreg": 1, "ctypes.windll": 7},
    "stellarhub/engine/startapps.py": {"ctypes.windll": 2},
    "stellarhub/engine/storage.py": {"import winreg": 1, "ctypes.windll": 8},
    "stellarhub/engine/system.py": {"import winreg": 1, "ctypes.windll": 3},
    "stellarhub/engine/telemetry.py": {"import winreg": 2, "ctypes.windll": 2},
    "stellarhub/engine/updater.py": {"import winreg": 1, "ctypes.windll": 1},
    "stellarhub/engine/wingetfail.py": {"ctypes.windll": 1},
    "stellarhub/i18n.py": {"ctypes.windll": 2},
    "stellarhub/instance.py": {"ctypes.windll": 4},
    "stellarhub/log.py": {"ctypes.windll": 2},
    "stellarhub/paths.py": {"ctypes.windll": 1},
    "stellarhub/schtask.py": {"ctypes.windll": 1},
    "stellarhub/startup.py": {"import winreg": 1, "ctypes.windll": 3},
    "stellarhub/winmgr.py": {"import winreg": 1, "ctypes.windll": 13},
}


def code_only(path):
    """The file's code without its comments and strings (a docstring that names sys.platform is not a check)."""
    with open(path, "rb") as fh:
        src = fh.read()
    out = []
    try:
        for tok in tokenize.tokenize(io.BytesIO(src).readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING, tokenize.ENCODING):
                continue
            if tok.type in (tokenize.NEWLINE, tokenize.NL):
                out.append("\n")
            elif hasattr(tokenize, "FSTRING_MIDDLE") and tok.type == tokenize.FSTRING_MIDDLE:
                continue
            else:
                out.append(tok.string + " ")
    except (tokenize.TokenError, SyntaxError):
        return src.decode("utf-8", "replace")
    return "".join(out)


def count(path):
    text = code_only(path)
    return {k: n for k, rx in PATTERNS.items() if (n := len(rx.findall(text)))}


def python_files():
    for base in ("stellarhub",):
        for d, dirs, files in os.walk(os.path.join(ROOT, base)):
            dirs[:] = [x for x in dirs if x not in ("vendor", "__pycache__", "ui")]
            for f in files:
                if f.endswith(".py"):
                    yield os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/")
    for f in os.listdir(ROOT):
        if f.endswith(".py"):
            yield f


def allowed(rel):
    return rel in ALLOWED_FILES or rel.startswith(ALLOWED_DIRS)


class NoNewSystemChecks(unittest.TestCase):
    def test_no_new_checks_outside_the_platform_layer(self):
        new = []
        for rel in python_files():
            if allowed(rel):
                continue
            had = BASELINE.get(rel, {})
            for k, n in count(os.path.join(ROOT, rel)).items():
                if n > had.get(k, 0):
                    new.append(f"{rel}: {n} x {k} (allowed: {had.get(k, 0)})")
        self.assertEqual(new, [], "a system check outside stellarhub/platform/, run.py and app.py: put it behind "
                                  "platform.get(...) or caps (plan.md 2.1, principle 4)")

    def test_the_baseline_only_lists_files_that_exist(self):
        # a file that was removed or moved takes its entry with it (else the list would allow a new file there)
        gone = [rel for rel in BASELINE if not os.path.isfile(os.path.join(ROOT, rel))]
        self.assertEqual(gone, [])

    def test_the_counter_sees_code_and_not_comments(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write('"""sys.platform in a docstring, import winreg, ctypes.windll"""\n'
                     "# sys.platform in a comment\n"
                     "import sys\n"
                     "if sys.platform == 'win32':\n"
                     "    import winreg\n"
                     "    k = ctypes.windll.user32\n"
                     "    from ctypes import windll\n"
                     "s = f'{sys.platform}'\n")
        try:
            got = count(fh.name)
        finally:
            os.unlink(fh.name)
        self.assertEqual(got.get("import winreg"), 1)
        self.assertEqual(got.get("ctypes.windll"), 2)
        self.assertGreaterEqual(got.get("sys.platform", 0), 1)


if __name__ == "__main__":
    unittest.main()
