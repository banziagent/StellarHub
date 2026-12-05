"""pythonnet (.NET), ready for whichever thread needs it first.

The start loads pythonnet on the prefetch thread (pywebview's WinForms backend imports it) while the main thread and the
engine's workers may want it too. pythonnet puts its `clr` module in sys.modules a moment before it adds the import hook
for .NET namespaces, so an `import clr` that lands in that moment returns at once and the next `from Microsoft.Win32 import
...` fails with "No module named 'Microsoft'". 2 starts in 106 in a real log lost the session-end hook and the Windows
theme watch that way. load() waits (bounded) for pythonnet to have finished."""
import sys
import time

TIMEOUT_S = 15.0


def loaded():
    """True once pythonnet's start has finished (its import hook is in place). Without pythonnet in sys.modules there is
    no load under way to wait for (a stand-in clr in a test)."""
    pn = sys.modules.get("pythonnet")
    return pn is None or bool(getattr(pn, "_LOADED", True))


def load(timeout=TIMEOUT_S):
    """The clr module, with pythonnet loaded completely. Another thread halfway through loading it is waited for; an
    import that fails raises as the import does (ImportError), and so does a load that never finishes."""
    try:  # (the start's prefetch did this already; a process that loads .NET without it, e.g. a test, does it here)
        from . import clrffi
        clrffi.install()
    except Exception:  # noqa: BLE001  pythonnet then parses its declarations itself, as before
        pass
    import clr  # the module lock makes a second thread wait while the first runs clr.py, but not after its last step
    end = time.monotonic() + timeout
    while not loaded():
        if time.monotonic() > end:
            raise ImportError("pythonnet did not finish loading")
        time.sleep(0.005)
    return clr
