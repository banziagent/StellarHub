"""StellarHub's two on-demand scheduled tasks (open as administrator, and the updater), created from XML.

`schtasks /create /tr ...` leaves Windows' defaults, which broke StellarHub on laptops and long sessions:
  * "Start the task only if the computer is on AC power": on battery the task stayed queued, so StellarHub with
    "Always open as administrator" didn't open at all (and the updater never ran);
  * a 72-hour execution limit, after which Windows ends the program the task started;
  * priority 7 (below normal), which the program and everything it starts inherit.
The XML sets all of that explicitly. The tasks have no trigger: they only run when StellarHub asks for them.

Every operation (create, read, run, end, delete) goes through the Task Scheduler's own COM interface (ITaskService,
the documented API Windows' Task Scheduler window uses), inside this process: no schtasks.exe started with a hidden
window, which antivirus behaviour engines weigh as persistence (issue #40, Defender's Behavior:Win32/Persistence.A!ml;
issue #7). schtasks.exe is only the fallback when that interface can't be reached at all. The tasks carry a plain
author, source and description that say what they are, that they have no trigger, and how to remove them.
"""
import ctypes
import os
import subprocess
import tempfile
from xml.sax.saxutils import escape

NO_WINDOW = 0x08000000
AUTHOR = "StellarHub"
SOURCE = "StellarHub (https://github.com/estebanarosemena/StellarHub)"
ON_DEMAND = (" It has no trigger: it never runs on its own, only when StellarHub asks for it. Turning the setting off "
             "or uninstalling StellarHub removes it.")

_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Source>{source}</Source>
    <Author>{author}</Author>
    <Description>{desc}</Description>
  </RegistrationInfo>
  <Triggers />
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>{multi}</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{args}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def _user():
    """The account of this process's own token (DOMAIN, user). %USERDOMAIN% and %USERNAME% are only the fallback:
    they are the user's to change (HKCU Environment), and the tasks run with highest privileges as the account
    named here."""
    try:
        import ctypes
        buf, n = ctypes.create_unicode_buffer(512), ctypes.c_ulong(512)
        if ctypes.windll.secur32.GetUserNameExW(2, buf, ctypes.byref(n)) and buf.value:  # NameSamCompatible
            return buf.value
    except Exception:
        pass
    dom, name = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    return f"{dom}\\{name}" if dom and name else name


def task_xml(command, args="", desc="", multi="Parallel", limit="PT0S"):
    return _XML.format(command=escape(command), args=escape(args), desc=escape(desc), user=escape(_user()),
                       multi=multi, limit=limit, author=escape(AUTHOR), source=escape(SOURCE))


# ---------------------------------------------------------------- the Task Scheduler's COM interface
_CLSID_TASKSCHEDULER = "{0F87369F-A4E5-4CFC-BD3E-73E6154572DD}"
_IID_ITASKSERVICE = "{2FABA4C7-4DA9-4013-9697-20CC3FD40F85}"
TASK_VALIDATE_ONLY, TASK_CREATE_OR_UPDATE = 0x1, 0x6
TASK_LOGON_INTERACTIVE_TOKEN = 3
_NOT_FOUND = (0x80070002, 0x80070003)   # the task, or its folder, is not there
_EXISTS = 0x800700B7                    # a folder made meanwhile by someone else


class TaskError(OSError):
    def __init__(self, hr, what=""):
        self.hr = hr & 0xFFFFFFFF
        super().__init__(f"{what}: {self.hr:#010x}")

    @property
    def missing(self):
        return self.hr in _NOT_FOUND


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


class _VARIANT(ctypes.Structure):
    """An empty VARIANT (VT_EMPTY) for the optional arguments: 16 bytes on 32-bit Windows, 24 on 64-bit."""
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("v1", ctypes.c_void_p), ("v2", ctypes.c_void_p)]


# vtable slots (taskschd.h: IUnknown 0-2, IDispatch 3-6, then each interface's own methods in order)
_RELEASE = 2
_SVC_GETFOLDER, _SVC_CONNECT = 7, 10
_FOLDER_CREATEFOLDER, _FOLDER_GETTASK, _FOLDER_DELETETASK, _FOLDER_REGISTERTASK = 11, 13, 15, 16
_TASK_RUN, _TASK_XML, _TASK_STOP = 12, 20, 23


class Scheduler:
    """ITaskService through raw COM (no pywin32 or comtypes), for one short session on one thread: connect, do one or
    two things, close(). Task names are paths below the root folder ("StellarHub\\Update")."""

    def __init__(self):
        self._ole = ctypes.WinDLL("ole32")
        self._aut = ctypes.WinDLL("oleaut32")
        self._aut.SysAllocString.restype = ctypes.c_void_p
        self._aut.SysAllocString.argtypes = [ctypes.c_wchar_p]
        self._aut.SysFreeString.argtypes = [ctypes.c_void_p]
        hr = self._ole.CoInitializeEx(None, 0) & 0xFFFFFFFF   # multithreaded; S_FALSE: already; RPC_E_CHANGED_MODE:
        self._uninit = hr in (0, 1)                          # the thread has its own apartment, which works as well
        self._svc = None
        try:
            clsid, iid = _GUID(), _GUID()
            self._ole.CLSIDFromString(ctypes.c_wchar_p(_CLSID_TASKSCHEDULER), ctypes.byref(clsid))
            self._ole.CLSIDFromString(ctypes.c_wchar_p(_IID_ITASKSERVICE), ctypes.byref(iid))
            p = ctypes.c_void_p()
            hr = self._ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(p))
            if hr != 0 or not p.value:
                raise TaskError(hr, "CoCreateInstance")
            self._svc = p.value
            e = _VARIANT()
            self._call(self._svc, _SVC_CONNECT, e, e, e, e, argtypes=(_VARIANT,) * 4, what="Connect")
        except BaseException:
            self.close()
            raise

    # ---- plumbing
    @staticmethod
    def _call(obj, index, *args, argtypes=(), what=""):
        vt = ctypes.cast(ctypes.c_void_p(obj), ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        hr = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vt[index])(obj, *args)
        if hr < 0:
            raise TaskError(hr, what or f"slot {index}")
        return hr

    def _release(self, obj):
        if obj:
            try:
                self._call(obj, _RELEASE)
            except Exception:
                pass

    def _bstr(self, text):
        b = self._aut.SysAllocString(text)
        if not b:
            raise MemoryError("SysAllocString")
        return b

    def _with_bstr(self, obj, index, text, *rest, argtypes=(), what=""):
        """Calls a method whose first argument is a BSTR; returns the interface pointer it gives back (last arg)."""
        b, out = self._bstr(text), ctypes.c_void_p()
        try:
            self._call(obj, index, ctypes.c_void_p(b), *rest, ctypes.byref(out),
                       argtypes=(ctypes.c_void_p, *argtypes, ctypes.POINTER(ctypes.c_void_p)), what=what)
        finally:
            self._aut.SysFreeString(b)
        return out.value

    @staticmethod
    def split(name):
        parts = [p for p in str(name).replace("/", "\\").split("\\") if p]
        if not parts:
            raise ValueError("no task name")
        return "\\" + "\\".join(parts[:-1]), parts[-1]

    def _folder(self, path, create=False):
        try:
            return self._with_bstr(self._svc, _SVC_GETFOLDER, path, what="GetFolder")
        except TaskError as e:
            if not (create and e.missing):
                raise
        root = self._with_bstr(self._svc, _SVC_GETFOLDER, "\\", what="GetFolder")
        try:
            return self._with_bstr(root, _FOLDER_CREATEFOLDER, path.strip("\\"), _VARIANT(), argtypes=(_VARIANT,),
                                   what="CreateFolder")
        except TaskError as e:
            if e.hr != _EXISTS:
                raise
            return self._with_bstr(self._svc, _SVC_GETFOLDER, path, what="GetFolder")
        finally:
            self._release(root)

    def _task(self, name):
        """The registered task (an interface pointer to release), or None when it (or its folder) is not there."""
        folder_path, leaf = self.split(name)
        try:
            folder = self._folder(folder_path)
        except TaskError as e:
            if e.missing:
                return None
            raise
        try:
            return self._with_bstr(folder, _FOLDER_GETTASK, leaf, what="GetTask")
        except TaskError as e:
            if e.missing:
                return None
            raise
        finally:
            self._release(folder)

    # ---- what StellarHub uses
    def xml(self, name):
        """The task's definition, or '' when there is no such task."""
        t = self._task(name)
        if not t:
            return ""
        out = ctypes.c_void_p()
        try:
            self._call(t, _TASK_XML, ctypes.byref(out), argtypes=(ctypes.POINTER(ctypes.c_void_p),), what="get_Xml")
            return ctypes.wstring_at(out.value) if out.value else ""
        finally:
            if out.value:
                self._aut.SysFreeString(out.value)
            self._release(t)

    def register(self, name, xml, flags=TASK_CREATE_OR_UPDATE):
        """Creates or replaces the task from its XML (TASK_VALIDATE_ONLY: only checks it, registers nothing)."""
        folder_path, leaf = self.split(name)
        folder = self._folder(folder_path, create=not flags & TASK_VALIDATE_ONLY)
        b = self._bstr(xml)
        try:
            e = _VARIANT()
            got = self._with_bstr(folder, _FOLDER_REGISTERTASK, leaf, ctypes.c_void_p(b), flags, e, e,
                                  TASK_LOGON_INTERACTIVE_TOKEN, e,
                                  argtypes=(ctypes.c_void_p, ctypes.c_long, _VARIANT, _VARIANT, ctypes.c_int, _VARIANT),
                                  what="RegisterTask")
            self._release(got)
        finally:
            self._aut.SysFreeString(b)
            self._release(folder)
        return True

    def run(self, name):
        t = self._task(name)
        if not t:
            return False
        running = ctypes.c_void_p()
        try:
            self._call(t, _TASK_RUN, _VARIANT(), ctypes.byref(running),
                       argtypes=(_VARIANT, ctypes.POINTER(ctypes.c_void_p)), what="Run")
            return True
        finally:
            self._release(running.value)
            self._release(t)

    def stop(self, name):
        t = self._task(name)
        if not t:
            return False
        try:
            self._call(t, _TASK_STOP, 0, argtypes=(ctypes.c_long,), what="Stop")
            return True
        finally:
            self._release(t)

    def delete(self, name):
        """True when it was deleted, False when there was no such task."""
        folder_path, leaf = self.split(name)
        try:
            folder = self._folder(folder_path)
        except TaskError as e:
            if e.missing:
                return False
            raise
        b = None
        try:
            b = self._bstr(leaf)
            self._call(folder, _FOLDER_DELETETASK, ctypes.c_void_p(b), 0,
                       argtypes=(ctypes.c_void_p, ctypes.c_long), what="DeleteTask")
            return True
        except TaskError as e:
            if e.missing:
                return False
            raise
        finally:
            if b:
                self._aut.SysFreeString(b)
            self._release(folder)

    def close(self):
        self._release(self._svc)
        self._svc = None
        if self._uninit:
            self._uninit = False
            try:
                self._ole.CoUninitialize()
            except Exception:
                pass


def _service():
    """A connected Scheduler, or None when the COM interface can't be reached (then schtasks.exe is the fallback)."""
    try:
        return Scheduler()
    except Exception as e:  # noqa: BLE001
        print("[tasks] the Task Scheduler's interface is not available:", e, flush=True)
        return None


def _with_service(fn):
    """fn(scheduler) through COM: (True, result). A refusal from the Task Scheduler itself (access denied, a task it
    won't take) is an answer too: (True, None), and schtasks.exe would only be refused the same way. (False, None)
    when the interface could not be used at all: then the caller falls back to schtasks.exe."""
    s = _service()
    if s is None:
        return False, None
    try:
        return True, fn(s)
    except TaskError as e:
        print("[tasks]", e, flush=True)
        return True, None
    except Exception as e:  # noqa: BLE001
        print("[tasks]", e, flush=True)
        return False, None
    finally:
        s.close()


def _schtasks(args, timeout):
    """The fallback: schtasks.exe. Its CompletedProcess, or None when it could not run."""
    try:
        return subprocess.run(["schtasks", *args], capture_output=True, creationflags=NO_WINDOW, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def create(name, command, args="", desc="", multi="Parallel", limit="PT0S"):
    """Creates or replaces the task (needs administrator rights). True if it worked."""
    xml = task_xml(command, args, desc, multi, limit)
    ok, done = _with_service(lambda s: s.register(name, xml))
    if ok:
        return bool(done)
    return _create_schtasks(name, xml)


def _create_schtasks(name, xml):
    fd, path = tempfile.mkstemp(suffix=".xml", prefix="stellarhub-task-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(xml.encode("utf-16"))  # with BOM, as schtasks wants
        r = subprocess.run(["schtasks", "/create", "/tn", name, "/xml", path, "/f"], capture_output=True,
                           creationflags=NO_WINDOW, timeout=30)  # a stuck Task Scheduler must not hold the updater
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def query_xml(name):
    """The task's definition as text, or '' if it doesn't exist."""
    ok, xml = _with_service(lambda s: s.xml(name))
    if ok:
        return xml or ""
    r = _schtasks(["/query", "/tn", name, "/xml"], 10)
    if r is None or r.returncode != 0:
        return ""
    raw = r.stdout
    return raw.decode("utf-16", "replace") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("oem", "replace")


def exists(name):
    return bool(query_xml(name))


def run(name, timeout=15):
    """Starts the task now. True if Windows accepted it (a Task Scheduler that does not answer is a failed run)."""
    ok, got = _with_service(lambda s: s.run(name))
    if ok:
        return bool(got)
    r = _schtasks(["/run", "/tn", name], timeout)
    return r is not None and r.returncode == 0


def delete(name):
    """Removes the task if it is there. True when one was removed."""
    ok, got = _with_service(lambda s: s.delete(name))
    if ok:
        return bool(got)
    r = _schtasks(["/delete", "/tn", name, "/f"], 15)
    return r is not None and r.returncode == 0


def outdated(xml):
    """True for a task made the old way (it doesn't start on battery, or Windows ends it after a while)."""
    if not xml:
        return False
    return ("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" not in xml
            or "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>" not in xml
            or "<Priority>4</Priority>" not in xml)


def end(name):
    """Stops (or drops from the queue) a running instance of the task."""
    ok, _ = _with_service(lambda s: s.stop(name))
    if not ok:
        _schtasks(["/end", "/tn", name], 10)
