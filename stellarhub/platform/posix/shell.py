"""macOS and Linux (shared): the desktop around the app (base.shell).
Skeleton from WP-0; owner: WP-A."""
from ..base import todo

is_admin = todo("posix.shell.is_admin", "WP-A")
open_path = todo("posix.shell.open_path", "WP-A")
reveal = todo("posix.shell.reveal", "WP-A")
open_url = todo("posix.shell.open_url", "WP-A")
language = todo("posix.shell.language", "WP-A")
system_dark = todo("posix.shell.system_dark", "WP-A")
alert = todo("posix.shell.alert", "WP-A")
confirm = todo("posix.shell.confirm", "WP-A")

__all__ = ['is_admin', 'open_path', 'reveal', 'open_url', 'language', 'system_dark', 'alert', 'confirm']
