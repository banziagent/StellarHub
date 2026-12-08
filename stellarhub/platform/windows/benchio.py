"""Windows: the Benchmark's uncached disk I/O and CPU pinning (base.benchio), with engine/benchmark.py's own kernel32
set-up (the same CreateFileW flags, VirtualAlloc'd buffers, SetThreadAffinityMask, msvcrt memcmp). The Benchmark
itself keeps its IOCP test unchanged (one thread, real queue depth through overlapped I/O); these are the same calls
behind the shared interface, one synchronous request at a time per thread. Owner: WP-B."""
import ctypes

ALIGN = 4096


class Handle:
    __slots__ = ("h", "direct", "path")

    def __init__(self, h, direct, path):
        self.h, self.direct, self.path = h, direct, path


def _b():
    from ...engine import benchmark
    return benchmark


def open_direct(path, size, write):
    """FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH, as the Benchmark opens its test file; the file is created
    (write=True) and sized to `size` bytes. OSError when Windows refuses."""
    b = _b()
    h = b._open(path, b.F_NO_BUFFERING | b.F_WRITE_THROUGH, b.CREATE_ALWAYS if write else b.OPEN_EXISTING)
    if write and size:
        k32 = b.k32
        dist = ctypes.c_longlong(int(size))
        k32.SetFilePointerEx.argtypes = [ctypes.c_void_p, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint32]
        k32.SetEndOfFile.argtypes = [ctypes.c_void_p]
        if not (k32.SetFilePointerEx(h, dist, None, 0) and k32.SetEndOfFile(h)):
            err = ctypes.get_last_error()
            k32.CloseHandle(h)
            raise OSError(err, "SetEndOfFile")
    return Handle(h, True, path), True


class _Mem:
    """VirtualAlloc'd memory (page-aligned), freed when collected."""

    def __init__(self, n):
        self.n = n
        self.addr = _b().k32.VirtualAlloc(None, n, 0x3000, 0x04)
        if not self.addr:
            raise MemoryError

    def __del__(self):
        try:
            if self.addr:
                _b().k32.VirtualFree(self.addr, 0, 0x8000)
        except Exception:  # noqa: BLE001
            pass
        self.addr = None


def aligned(n):
    n = max(ALIGN, (int(n) + ALIGN - 1) // ALIGN * ALIGN)
    mem = _Mem(n)
    return mem, memoryview((ctypes.c_char * n).from_address(mem.addr)).cast("B")


def _io(handle, view, offset, write):
    b = _b()
    ov = b._OV()
    ov.Offset, ov.OffsetHigh = offset & 0xFFFFFFFF, offset >> 32
    n = ctypes.c_uint32()
    addr = ctypes.addressof((ctypes.c_char * len(view)).from_buffer(view))
    fn = b.k32.WriteFile if write else b.k32.ReadFile
    if not fn(handle.h, addr, len(view), ctypes.byref(n), ctypes.byref(ov)):
        raise OSError(ctypes.get_last_error(), "WriteFile" if write else "ReadFile")
    return n.value


def pread(handle, view, offset):
    return _io(handle, view, offset, False)


def pwrite(handle, view, offset):
    return _io(handle, view, offset, True)


def close(handle):
    try:
        _b().k32.CloseHandle(handle.h)
    except Exception:  # noqa: BLE001
        pass


def pin(cpu):
    """The calling thread on logical CPU `cpu` (the first 64, as the Benchmark's _pin)."""
    if cpu is None or not 0 <= int(cpu) < 64:
        return False
    k32 = _b().k32
    try:
        return bool(k32.SetThreadAffinityMask(k32.GetCurrentThread(), 1 << int(cpu)))
    except Exception:  # noqa: BLE001
        return False


def memcmp(a, b, n):
    return _b()._memcmp(a, b, n)
