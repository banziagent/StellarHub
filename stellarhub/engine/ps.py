"""Run PowerShell and console programs without opening windows, in UTF-8, with live output when needed."""
import codecs
import ctypes
import json
import os
import queue
import subprocess
import threading
import time

from .. import platform as _platform
from ..i18n import tr

# CREATE_NO_WINDOW. macOS / Linux (4.0.0): 0, the only creationflags subprocess takes there (a console program
# opens no window anyway), so run() and the modules that pass it work on any system
NO_WINDOW = 0 if _platform.POSIX else 0x08000000
_PRE = ("$ProgressPreference='SilentlyContinue'; $ErrorActionPreference='Continue'; "
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8; ")
# At startup several modules query Windows at once; a dozen PowerShell processes in parallel starve each
# other and hit their timeouts on a busy PC. At most 5 run at the same time; the rest wait their turn,
# and a script's timeout only starts counting once it actually runs. Slow reads (a timeout of 60 s or more:
# the Store apps list, driver inventory...) may hold at most 2 of those slots, so they can never leave the quick
# ones queueing behind them (seen as Super Optimizer and Privacy "loading" for minutes in administrator mode,
# where those slow reads take longest). Nobody waits for a slot forever: after SLOT_WAIT seconds it gives up
# with the usual "Windows took too long" error, so the screen shows a message instead of loading for good.
_SLOTS = threading.BoundedSemaphore(5)
_SLOW = threading.BoundedSemaphore(2)
SLOT_WAIT = 150


class _Slot:
    def __init__(self, slow):
        self.gates = (_SLOW, _SLOTS) if slow else (_SLOTS,)
        self.held = []

    def __enter__(self):
        for g in self.gates:
            if not g.acquire(timeout=SLOT_WAIT):
                self.__exit__()
                raise _timeout_error()
            self.held.append(g)
        return self

    def __exit__(self, *a):
        while self.held:
            self.held.pop().release()


class ToolError(RuntimeError):
    """A Windows tool did not answer or is missing. The message is short, translated and fit for the user."""


def _missing(cmd):
    exe = cmd[0] if isinstance(cmd, (list, tuple)) and cmd else str(cmd)
    name = os.path.basename(str(exe))
    if name.lower().endswith(".exe"):
        name = name[:-4]
    return ToolError(tr("{tool} isn't available on this PC.", tool=name or "Windows"))


def _timeout_error():
    return ToolError(tr("Windows took too long to answer. Try again."))


def kill_tree(p):
    """Kills a process and everything it started (an installer launched by winget, a child of PowerShell)."""
    try:
        if p.poll() is None:
            if _platform.POSIX:     # no taskkill there: its children through psutil, then itself below
                import psutil
                for c in psutil.Process(p.pid).children(recursive=True):
                    try:
                        c.kill()
                    except psutil.Error:
                        pass
            else:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=15,
                               creationflags=NO_WINDOW)
    except Exception:
        pass
    try:
        p.kill()
    except Exception:
        pass


def ps(script, timeout=None):
    """Returns the output (text) of a PowerShell script. Raises ToolError (short, translated) if PowerShell is
    missing or takes longer than `timeout` (90 s when not given); on a timeout the whole process tree is killed.
    An explicit timeout of 60 s or more marks a slow read (see _SLOW)."""
    slow = timeout is not None and timeout >= 60
    timeout = timeout or 90
    with _Slot(slow):
        try:
            # no "-ExecutionPolicy Bypass": the policy never applies to a -Command string, and the Windows modules
            # these scripts use load under any policy; on a command line it is what malware droppers look like
            p = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive",
                                  "-Command", _PRE + script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except FileNotFoundError:
            raise _missing(["PowerShell"])
        try:
            out, _err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            try:
                p.communicate(timeout=5)
            except Exception:
                pass
            raise _timeout_error()
    return out.decode("utf-8", "replace")


def ps_json(script, timeout=None, as_list=False):
    """Runs `script | ConvertTo-Json` and returns the object. With as_list it always returns a list."""
    # strip(): in PowerShell 5 a line cannot start with "|"
    out = ps(f"{script.strip()} | ConvertTo-Json -Depth 6 -Compress", timeout=timeout).strip()
    if not out:
        return [] if as_list else None
    try:
        data = json.loads(out)
    except ValueError:
        return [] if as_list else None
    if as_list and not isinstance(data, list):
        data = [data]
    return data


def gather(*calls):
    """Runs independent reads at the same time (each `call` is a zero-argument function) and returns their results in
    order. Every call finishes before this returns; if some failed, the first exception is raised afterwards."""
    if len(calls) < 2:
        return [c() for c in calls]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(calls)) as ex:
        futs = [ex.submit(c) for c in calls]
    return [f.result() for f in futs]


def run(cmd, on_line=None, timeout=None, cwd=None, encoding=None, job=None, raise_on_timeout=False):
    """Runs a program. With on_line it gets each line as soon as it is printed (for live consoles).
    The output is read on its own thread, so a silent program cannot hold back Cancel or the timeout: if `job` is
    cancelled, or `timeout` seconds pass in total, the whole process tree is killed. A timeout returns what was
    read so far, or raises subprocess.TimeoutExpired with raise_on_timeout. Raises ToolError if the program is
    missing. Returns (exit code, full output)."""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             cwd=cwd, creationflags=NO_WINDOW)
    except FileNotFoundError:
        raise _missing(cmd)
    q = queue.Queue()

    def reader():
        try:
            for raw in iter(p.stdout.readline, b""):
                q.put(raw)
        except (OSError, ValueError):
            pass
        q.put(None)
    threading.Thread(target=reader, daemon=True).start()
    out = []
    enc = encoding or "utf-8"
    wide = {}   # set once a line came in UTF-16: the following ones are too, even those with few zero bytes (CJK)
    t0 = time.monotonic()
    ended = None
    timed_out = False
    while True:
        now = time.monotonic()
        if job is not None and job.cancelled:
            kill_tree(p)
            break
        if timeout and now - t0 > timeout:
            timed_out = True
            kill_tree(p)
            break
        try:
            raw = q.get(timeout=0.25)
        except queue.Empty:
            raw = b""
        if raw is None:
            break
        if raw:
            line = _decode(raw, enc, wide)
            out.append(line)
            if on_line:
                on_line(line.rstrip("\r\n"))
        if ended is None and p.poll() is not None:
            ended = time.monotonic()
        if ended is not None and q.empty() and time.monotonic() - ended > 1.5:
            break  # the program is over and a child it started still holds the pipe
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        kill_tree(p)
    # lines the reader had queued before the kill
    while True:
        try:
            raw = q.get_nowait()
        except queue.Empty:
            break
        if raw:
            out.append(_decode(raw, enc, wide))
    if timed_out and raise_on_timeout:
        raise subprocess.TimeoutExpired(cmd, timeout)
    return p.returncode, "".join(out)


def console_codecs():
    """The two code pages a console program may write in when its output is piped: the OEM one (ipconfig, vssadmin)
    and the ANSI one (chkdsk, pnputil), e.g. cp866 and cp1251 in Russian, cp850 and cp1252 in Western Europe. One
    entry where both are the same (Chinese, Japanese, Korean)."""
    out = []
    try:
        k = ctypes.windll.kernel32
        for cp in (k.GetOEMCP(), k.GetACP()):
            name = f"cp{cp}"
            codecs.lookup(name)
            if name not in out:
                out.append(name)
    except Exception:
        pass
    return out or ["cp850"]


_BOX = range(0x2500, 0x2600)  # box drawing, blocks, geometric shapes: what text in the wrong code page turns into
_TEXT_MARKS = "«»°№–—‘’“”…"


def oddness(text):
    """How unlike real text `text` looks: replacement and control characters, box drawing, symbols stuck to letters,
    a capital right after a small letter ("ЁрёяЁхфхыхэш", "vÚrification"). Only the non-ASCII characters count, so two
    readings of the same bytes compare on what they actually differ in."""
    bad, prev = 0, ""
    for ch in text:
        o = ord(ch)
        if o >= 0x80:
            if ch == "�" or o < 0xA0:
                bad += 3
            elif o in _BOX:
                bad += 2
            elif not (ch.isalpha() or ch.isspace()) and ch not in _TEXT_MARKS:
                bad += 2 if prev.isalpha() else 1
            if ch.isalpha() and ch.isupper() and prev.isalpha() and prev.islower():
                bad += 2
        prev = ch
    return bad


def console_text(raw, codecs_=None, prefer=None):
    """(text, codec) of a console program's bytes (not UTF-16): UTF-8 when they are valid UTF-8 with something beyond
    ASCII (netsh), else whichever of the OEM and ANSI code pages reads as real text; `prefer` (the code page the same
    program used before) wins a tie. Issue #43: chkdsk's Russian output was read as OEM (cp866) and came out as
    "┬ёхую хфшэшў ЁрёяЁхфхыхэш": piped, it writes the ANSI code page (cp1251)."""
    cands = list(codecs_ or console_codecs())
    if not any(b >= 0x80 for b in raw):
        return raw.decode("ascii", "replace"), prefer or cands[0]
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    if prefer in cands:
        cands.remove(prefer)
        cands.insert(0, prefer)
    best = None
    for c in cands:
        try:
            s = raw.decode(c, "replace")
        except LookupError:
            continue
        score = oddness(s)
        if best is None or score < best[0]:
            best = (score, s, c)
    return (best[1], best[2]) if best else (raw.decode("latin-1"), "latin-1")


def _decode(raw, enc, wide=None):
    """Text of a console program's output (a whole output, or one line of it with `wide`, a dict run() keeps per
    program). sfc/dism/chkdsk write UTF-16 or the OEM code page depending on the version."""
    if (wide is not None and wide.get("on")) or raw.count(b"\x00") > len(raw) // 3:
        if wide is not None:
            wide["on"] = True
        # read line by line on b"\n", UTF-16 text splits after the "\n" byte: its 0 starts the next line. Without
        # putting it back every line after the first came out as CJK-looking garbage ("䐀攀戀攀...")
        if raw[:1] == b"\x00":
            raw = raw[1:]
        if len(raw) % 2:
            raw += b"\x00"
        return raw.decode("utf-16-le", "replace").replace("\x00", "")
    if enc == "oem":
        # "the console's code page" is not one: pnputil and chkdsk write the ANSI one, vssadmin the OEM one, netsh
        # UTF-8. Each line is read in whichever makes real text (a fixed one garbled Russian and accented letters)
        text, used = console_text(raw, prefer=(wide or {}).get("cp"))
        if wide is not None:
            wide["cp"] = used
        return text
    try:
        return raw.decode(enc)
    except UnicodeDecodeError:
        return console_text(raw)[0]
