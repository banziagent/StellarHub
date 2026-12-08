"""macOS and Linux (shared): files and drives for the Storage Checker (base.fs).
Skeleton from WP-0; owner: WP-B."""
from ..base import todo

drives = todo("posix.fs.drives", "WP-B")
scandir = todo("posix.fs.scandir", "WP-B")
can_recycle = todo("posix.fs.can_recycle", "WP-B")
trash = todo("posix.fs.trash", "WP-B")
restore = todo("posix.fs.restore", "WP-B")
drive_type = todo("posix.fs.drive_type", "WP-B")

__all__ = ['drives', 'scandir', 'can_recycle', 'trash', 'restore', 'drive_type']
