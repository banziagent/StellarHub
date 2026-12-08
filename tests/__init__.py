import atexit
import os
import shutil
import tempfile

# Every temporary folder or file the tests make (tempfile.mkdtemp / mkstemp / TemporaryDirectory...) goes inside one
# folder for this run, removed when the run ends: tests that forget their own cleanup no longer leave folders behind
# in %TEMP% (hundreds had piled up). TEMP itself is unchanged, so the tests that use it (an 8.3 short path on CI) still
# see what they expect; only Python's tempfile default moves into the run folder, which sits inside it.
_RUN = tempfile.mkdtemp(prefix="stellarhub_tests_")
tempfile.tempdir = _RUN
atexit.register(shutil.rmtree, _RUN, True)

# The tests never write to C:\ProgramData\StellarHub: they use their own data folder.
os.environ.setdefault("STELLARHUB_DATA", os.path.join(_RUN, "stellarhub_testdata"))

# Nor to the user's own settings, logs and caches: %APPDATA%\StellarHub (paths.data_dir) and %LOCALAPPDATA%\StellarHub
# (paths.local_dir) are read from these variables, so for the test run they point inside the run folder. A test that
# saves settings without mocking can no longer touch the real settings.json. The real values stay available for the
# few tests that need to know them.
os.environ["STELLARHUB_TEST_REAL_APPDATA"] = os.environ.get("APPDATA", "")
os.environ["STELLARHUB_TEST_REAL_LOCALAPPDATA"] = os.environ.get("LOCALAPPDATA", "")
for _v in ("APPDATA", "LOCALAPPDATA"):
    os.environ[_v] = os.path.join(_RUN, _v.lower())
    os.makedirs(os.environ[_v], exist_ok=True)

# Engine messages are compared in English: pin the language whatever Windows uses.
os.environ.setdefault("STELLARHUB_LANG", "en")

# Nor the Task Scheduler: StellarHub reads, makes, runs and deletes its tasks through the Task Scheduler's COM interface
# (stellarhub/schtask.py), and a test that only mocks subprocess.run would reach the real one. For the run, that
# interface is "not available", so every task operation takes the schtasks.exe fallback that the tests mock; the tests
# of the COM layer itself hand in a fake service (tests/test_av_behaviour.py), and its one real check only reads.
from stellarhub import schtask as _schtask  # noqa: E402

_schtask._service = lambda: None

# Nor the PC's power (3.4.0, engine/powerctl.py): no test shuts down, restarts or sleeps this PC, nor stops a shutdown
# someone else scheduled on it (the install guard's AbortSystemShutdown): with this variable every one of those calls is
# only written to the log. The tests of powerctl replace the calls themselves and check what would have run.
os.environ["STELLARHUB_NO_POWER"] = "1"
