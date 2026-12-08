"""Windows: the Benchmark's uncached disk I/O and CPU pinning (base.benchio). engine/benchmark.py does it today
(FILE_FLAG_NO_BUFFERING, IOCP, SetThreadAffinityMask, msvcrt.memcmp); WP-B moves those calls here unchanged.
Owner: WP-B."""
from ..base import todo

ALIGN = 4096

open_direct = todo("windows.benchio.open_direct", "WP-B")
aligned = todo("windows.benchio.aligned", "WP-B")
pread = todo("windows.benchio.pread", "WP-B")
pwrite = todo("windows.benchio.pwrite", "WP-B")
close = todo("windows.benchio.close", "WP-B")
pin = todo("windows.benchio.pin", "WP-B")
memcmp = todo("windows.benchio.memcmp", "WP-B")
