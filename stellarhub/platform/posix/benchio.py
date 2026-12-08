"""macOS and Linux (shared): the Benchmark's disk test without the OS cache in the way, and CPU pinning (base.benchio).

  - Linux: O_DIRECT (the page cache is skipped; offsets, sizes and buffers aligned to ALIGN). Where the file system
    refuses it (tmpfs, some FUSE / ZFS / older btrfs setups) the file is opened cached, `direct` is False, and
    drop_cache() (fsync + posix_fadvise DONTNEED) empties the cache of the file between the test's passes.
  - macOS: fcntl F_NOCACHE on the open file (the unified buffer cache is not used for it).
  - Several threads, each with its own aligned buffer, calling preadv / pwrite on the same descriptor: the queue depth
    of the Windows test (IOCP) is the number of threads here; both calls let go of the interpreter lock.
  - pin(): os.sched_setaffinity for the calling thread on Linux; macOS has no way to pin a thread: False.

Nothing POSIX-only is imported at module level (the tests inspect this module on Windows). Owner: WP-B."""
import ctypes
import mmap
import os

ALIGN = 4096
_F_NOCACHE = 48          # macOS <sys/fcntl.h>


class Handle:
    """An open test file: its descriptor and whether the OS cache is bypassed."""
    __slots__ = ("fd", "direct", "path")

    def __init__(self, fd, direct, path):
        self.fd, self.direct, self.path = fd, direct, path


def open_direct(path, size, write):
    """base.benchio.open_direct: (Handle, direct)."""
    flags = os.O_RDWR | (os.O_CREAT if write else 0) | getattr(os, "O_CLOEXEC", 0)
    o_direct = getattr(os, "O_DIRECT", 0)
    fd, direct = None, False
    if o_direct:
        try:
            fd = os.open(path, flags | o_direct, 0o600)
            direct = True
        except OSError as e:
            import errno
            if e.errno not in (errno.EINVAL, errno.EOPNOTSUPP, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)):
                raise
    if fd is None:
        fd = os.open(path, flags, 0o600)
        if not o_direct:            # macOS: F_NOCACHE
            try:
                import fcntl
                fcntl.fcntl(fd, _F_NOCACHE, 1)
                direct = True
            except (ImportError, OSError):
                direct = False
    try:
        if write and size and os.fstat(fd).st_size < size:
            os.ftruncate(fd, size)
    except OSError:
        os.close(fd)
        raise
    return Handle(fd, direct, path), direct


def aligned(n):
    """base.benchio.aligned: anonymous memory (mmap: page-aligned, so aligned to ALIGN) and a view of it."""
    n = max(ALIGN, (int(n) + ALIGN - 1) // ALIGN * ALIGN)
    buf = mmap.mmap(-1, n)
    return buf, memoryview(buf)


def pread(handle, view, offset):
    """base.benchio.pread: into `view` (the aligned buffer itself: os.pread would read into a new, unaligned one)."""
    if hasattr(os, "preadv"):
        return os.preadv(handle.fd, [view], offset)
    data = os.pread(handle.fd, len(view), offset)
    view[:len(data)] = data
    return len(data)


def pwrite(handle, view, offset):
    """base.benchio.pwrite: straight from `view`."""
    return os.pwrite(handle.fd, view, offset)


def close(handle):
    """base.benchio.close."""
    try:
        os.close(handle.fd)
    except OSError:
        pass


def drop_cache(handle):
    """For a file opened without O_DIRECT (direct False): its written pages to the disk and out of the page cache,
    so the next reads come from the disk. Not part of base.benchio: the Benchmark calls it when it exists."""
    try:
        os.fsync(handle.fd)
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(handle.fd, 0, 0, os.POSIX_FADV_DONTNEED)
        return True
    except OSError:
        return False


def pin(cpu):
    """base.benchio.pin: the calling thread on logical CPU `cpu` (Linux); False where it cannot be done (macOS)."""
    if not hasattr(os, "sched_setaffinity") or cpu is None:
        return False
    try:
        os.sched_setaffinity(0, {int(cpu)})
        return True
    except (OSError, ValueError):
        return False


_memcmp = []


def memcmp(a, b, n):
    """base.benchio.memcmp: libc's memcmp over n bytes at addresses (or ctypes buffers) a and b."""
    if not _memcmp:
        import ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c") or None)
        f = libc.memcmp
        f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
        f.restype = ctypes.c_int
        _memcmp.append(f)
    return _memcmp[0](a, b, n)


__all__ = ['ALIGN', 'open_direct', 'aligned', 'pread', 'pwrite', 'close', 'pin', 'memcmp', 'drop_cache', 'Handle']
