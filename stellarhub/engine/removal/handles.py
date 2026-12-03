"""Which files running programs have open, from ONE snapshot of the system's handle table (in this process).

    open_files(order, deadline=None, on_step=None) -> {pid: [path, ...]}

`order` is the list of process ids to ask, in the order they should be asked (the cleaner puts the programs a person
uses first). Each one's file handles come from a single NtQuerySystemInformation(SystemExtendedHandleInformation)
call; a handle is copied into this process (DuplicateHandle, as psutil does), only handles of real disk files are
named (GetFileType: never a pipe, a console or a socket) and folders are left out, so the answer is what psutil's
Process.open_files() gives for each program. psutil asked the whole table again for every process (~0.1 s each,
holding the interpreter lock), so the cleaner needed 8 helper processes and ~15 s of CPU to cover them; here the
table is read once and every program takes a few milliseconds.

Asking a file's name can wait forever on a handle another thread of its program is blocked on (synchronous I/O):
the names are asked by a worker thread, and a worker stuck on one handle for HANG_S is left behind (its handle is
closed when Windows lets it go) and a fresh worker carries on with the next handle. Anything that goes wrong before
the table is read raises OSError, so the caller can fall back to psutil."""
import ctypes
import os
import struct
import threading
import time
from ctypes import wintypes as wt

HANG_S = 1.0                    # one handle's name not back in this long: that worker is stuck on it, go on without it
_SystemExtendedHandleInformation = 64
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004
_PROCESS_DUP_HANDLE = 0x0040
_DUPLICATE_SAME_ACCESS = 0x2
_FILE_TYPE_DISK = 1
_ObjectNameInformation = 1
_FileAttributeTagInfo = 9
_FILE_ATTRIBUTE_DIRECTORY = 0x10

_api = None


def _dlls():
    global _api
    if _api is None:
        nt = ctypes.WinDLL("ntdll")
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        nt.NtQuerySystemInformation.restype = ctypes.c_ulong
        nt.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        nt.NtQueryObject.restype = ctypes.c_ulong
        nt.NtQueryObject.argtypes = [wt.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        k.OpenProcess.restype = wt.HANDLE
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.GetCurrentProcess.restype = wt.HANDLE
        k.DuplicateHandle.restype = wt.BOOL
        k.DuplicateHandle.argtypes = [wt.HANDLE, wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.HANDLE), wt.DWORD, wt.BOOL, wt.DWORD]
        k.GetFileType.restype = wt.DWORD
        k.GetFileType.argtypes = [wt.HANDLE]
        k.GetFileInformationByHandleEx.restype = wt.BOOL
        k.GetFileInformationByHandleEx.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        k.CloseHandle.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.QueryDosDeviceW.restype = wt.DWORD
        k.QueryDosDeviceW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]
        k.GetFinalPathNameByHandleW.restype = wt.DWORD
        k.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
        _api = (nt, k)
    return _api


def _table():
    """The raw SYSTEM_HANDLE_INFORMATION_EX: (bytes, number of entries, entry format, header size)."""
    nt, _ = _dlls()
    size = 8 << 20
    for _ in range(8):
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_ulong()
        st = nt.NtQuerySystemInformation(_SystemExtendedHandleInformation, buf, size, ctypes.byref(got))
        if st == _STATUS_INFO_LENGTH_MISMATCH:
            size = max(size * 2, got.value + (1 << 20))
            continue
        if st & 0x80000000:
            raise OSError(f"NtQuerySystemInformation failed (0x{st:08X})")
        ptr = ctypes.sizeof(ctypes.c_void_p)
        # Object, UniqueProcessId, HandleValue (pointer-sized), GrantedAccess, CreatorBackTraceIndex, ObjectTypeIndex,
        # HandleAttributes, Reserved
        fmt = "<QQQIHHII" if ptr == 8 else "<IIIIHHII"
        n = struct.unpack_from("<Q" if ptr == 8 else "<I", buf, 0)[0]
        hdr = 2 * ptr
        if hdr + n * struct.calcsize(fmt) > size:
            raise OSError("handle table answer is shorter than it says")
        return buf, n, fmt, hdr
    raise OSError("handle table keeps growing")


def file_handles(pids):
    """{pid: [handle value, ...]} of the file handles of these processes, from one snapshot of the table. The type
    number of "File" is learned from a file this process holds open while the table is read."""
    want = set(pids)
    me = os.getpid()
    import msvcrt
    with open(os.path.abspath(__file__), "rb") as fh:
        mine = msvcrt.get_osfhandle(fh.fileno())
        buf, n, fmt, hdr = _table()
    esz = struct.calcsize(fmt)
    view = memoryview(buf)[hdr:hdr + n * esz]
    rows = struct.iter_unpack(fmt, view)
    ftype = None
    per = {}
    for _o, pid, hv, _a, _c, ty, _f, _r in rows:
        if pid == me and hv == mine:
            ftype = ty
        if pid in want:
            per.setdefault(pid, []).append((hv, ty))
    if ftype is None:
        raise OSError("the File object type was not found in the handle table")
    return {pid: [hv for hv, ty in hs if ty == ftype] for pid, hs in per.items()}


def _devices():
    r"""{'\device\harddiskvolume3': 'C:', ...} for the drive letters there are now."""
    _, k = _dlls()
    out = {}
    buf = ctypes.create_unicode_buffer(1024)
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if k.QueryDosDeviceW(c + ":", buf, 1024):
            out.setdefault(buf.value.lower(), c + ":")
    return out


def dos_path(native, devices):
    r"""'\Device\HarddiskVolume3\Users\x' -> 'C:\Users\x' (as psutil's convert_dos_path); a network file
    ('\Device\Mup\server\share\x') -> '\\server\share\x'; None for a device with no drive letter."""
    parts = native.split("\\")
    if len(parts) < 3 or parts[0]:
        return None
    root = "\\".join(parts[:3])
    low = root.lower()
    if low in ("\\device\\mup", "\\??\\unc"):
        if len(parts) < 5:
            return None
        return "\\\\" + "\\".join(parts[3:])
    if low.startswith("\\??\\"):
        return "\\".join(parts[2:])
    letter = devices.get(low)
    if not letter:
        return None
    return letter + native[len(root):] if len(native) > len(root) else letter + "\\"


def _final_path(k, h):
    """Windows' own DOS name of an open file (the \\\\?\\ prefix taken off), or None. Used when the device in the
    native name has no drive letter in this process's device map (a GitHub runner's C: did not map that way)."""
    buf = ctypes.create_unicode_buffer(1024)
    n = k.GetFinalPathNameByHandleW(h, buf, 1024, 0)        # FILE_NAME_NORMALIZED | VOLUME_NAME_DOS
    if not n or n >= 1024:
        return None
    p = buf.value
    if p.startswith("\\\\?\\UNC\\"):
        return "\\\\" + p[8:]
    if p.startswith("\\\\?\\"):
        return p[4:]
    return p


def _open_process(pid):
    """A handle of process pid that may copy its handles, or 0 (gone, protected, or another user's without admin)."""
    return _dlls()[1].OpenProcess(_PROCESS_DUP_HANDLE, False, pid) or 0


def _close(h):
    return _dlls()[1].CloseHandle(h)


class _Worker(threading.Thread):
    """Names the file handles of `work` ([(pid, handle value)], from position `start`) one by one. `busy` holds the
    (time it started, position) of the handle it is on (None between handles) so the caller can see it is stuck."""

    def __init__(self, work, start, deadline):
        super().__init__(daemon=True, name="sh-open-files")
        self.work, self.pos, self.deadline = work, start, deadline
        self.found = []           # (index in work, pid, native name, is a folder or None)
        self.busy = None
        self.left = False         # set by the caller: stuck, its later answers are not wanted
        self.error = None

    def run(self):
        try:
            self._run()
        except Exception as e:  # noqa: BLE001  (the caller must not take a half answer for a whole one)
            self.error = e

    def _run(self):
        opened = {}
        bufs = (ctypes.create_string_buffer(8192), (wt.DWORD * 2)(), ctypes.c_ulong())
        try:
            while self.pos < len(self.work) and not self.left:
                if self.deadline is not None and time.monotonic() > self.deadline:
                    break
                i = self.pos
                pid, hv = self.work[i]
                hp = opened.get(pid)
                if hp is None:
                    hp = opened[pid] = _open_process(pid)
                if hp:
                    self.busy = (time.monotonic(), i)
                    got = self.name_of(hp, hv, bufs)
                    self.busy = None
                    if got and not self.left:
                        self.found.append((i, pid) + got)
                self.pos = i + 1
        finally:
            for hp in opened.values():
                if hp:
                    _close(hp)

    @staticmethod
    def name_of(hp, hv, bufs):
        """(native name, is a folder or None) of handle hv of the process hp when it is a file on a disk, else None."""
        nt, k = _dlls()
        name_buf, tag, got = bufs
        dup = wt.HANDLE()
        if not k.DuplicateHandle(hp, hv, k.GetCurrentProcess(), ctypes.byref(dup), 0, False, _DUPLICATE_SAME_ACCESS):
            return None
        try:
            if k.GetFileType(dup) != _FILE_TYPE_DISK:       # pipes, consoles, sockets: never named (they can hang)
                return None
            if nt.NtQueryObject(dup, _ObjectNameInformation, name_buf, ctypes.sizeof(name_buf), ctypes.byref(got)) & 0x80000000:
                return None
            ln = struct.unpack_from("<H", name_buf, 0)[0]                   # UNICODE_STRING.Length (bytes)
            ptr = ctypes.c_void_p.from_buffer(name_buf, ctypes.sizeof(ctypes.c_void_p)).value
            if not ln or not ptr:
                return None
            native = ctypes.wstring_at(ptr, ln // 2)
            folder = None
            if k.GetFileInformationByHandleEx(dup, _FileAttributeTagInfo, tag, 8):
                folder = bool(tag[0] & _FILE_ATTRIBUTE_DIRECTORY)
            return native, folder, _final_path(k, dup)
        finally:
            k.CloseHandle(dup)


def open_files(order, deadline=None, on_step=None):
    """{pid: [path, ...]}: the regular files (not folders) each process in `order` has open, asked in that order.
    deadline (time.monotonic()) stops early, as psutil's time budget did; on_step(done, total) follows the processes.
    Raises OSError when the handle table can't be read (the caller falls back to psutil)."""
    order = list(dict.fromkeys(order))
    per = file_handles(order)
    work = [(pid, hv) for pid in order for hv in per.get(pid, ())]
    ends = {}           # position after a process's last handle -> how many processes are done by then
    pos = 0
    for n, pid in enumerate(order, 1):
        pos += len(per.get(pid, ()))
        ends[pos] = n
    devices = _devices()
    found = []
    start = 0
    procs_done = 0
    while start < len(work):
        w = _Worker(work, start, deadline)
        w.start()
        while True:
            w.join(0.05)
            if on_step:
                d = max([v for p, v in ends.items() if p <= w.pos] or [0])
                if d != procs_done:
                    procs_done = d
                    try:
                        on_step(d, len(order))
                    except Exception:  # noqa: BLE001
                        pass
            if not w.is_alive():
                if w.error is not None:
                    raise OSError(f"naming the open files failed: {w.error!r}")
                found += w.found
                start = len(work)
                break
            b = w.busy
            if b and time.monotonic() - b[0] > HANG_S:
                w.left = True               # stuck on one handle: keep what it found, skip that handle
                found += [f for f in list(w.found) if f[0] <= b[1]]
                start = b[1] + 1
                break
            if deadline is not None and time.monotonic() > deadline + HANG_S:
                w.left = True
                found += list(w.found)
                start = len(work)
                break
    if on_step:
        try:
            on_step(len(order), len(order))
        except Exception:  # noqa: BLE001
            pass
    out = {}
    unsure = set()
    for rec in found:
        _i, pid, native, folder = rec[:4]
        p = dos_path(native, devices) or (rec[4] if len(rec) > 4 else None)
        if not p or folder:
            continue
        if folder is None:          # the handle could not say (no read-attributes access): ask the disk, as psutil
            unsure.add(p)
        out.setdefault(pid, []).append(p)
    if unsure:
        dirs = set()
        for p in unsure:
            try:
                if os.path.isdir(p) or not os.path.exists(p):
                    dirs.add(p)
            except OSError:
                pass
        if dirs:
            out = {pid: [p for p in ps if p not in dirs] for pid, ps in out.items()}
    return out
