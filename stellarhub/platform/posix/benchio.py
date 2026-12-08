"""macOS and Linux (shared): uncached disk I/O and CPU pinning for the Benchmark (base.benchio).
Skeleton from WP-0; owner: WP-B."""
from ..base import todo

ALIGN = 4096

open_direct = todo("posix.benchio.open_direct", "WP-B")
aligned = todo("posix.benchio.aligned", "WP-B")
pread = todo("posix.benchio.pread", "WP-B")
pwrite = todo("posix.benchio.pwrite", "WP-B")
close = todo("posix.benchio.close", "WP-B")
pin = todo("posix.benchio.pin", "WP-B")
memcmp = todo("posix.benchio.memcmp", "WP-B")

__all__ = ['ALIGN', 'open_direct', 'aligned', 'pread', 'pwrite', 'close', 'pin', 'memcmp']
