"""macOS: files and drives for the Storage Checker (base.fs).
Skeleton from WP-0; owner: WP-B."""
from ..base import todo
from ..posix.fs import drives, scandir, can_recycle, drive_type  # noqa: F401  (shared with the other POSIX system)

trash = todo("macos.fs.trash", "WP-B")
restore = todo("macos.fs.restore", "WP-B")
