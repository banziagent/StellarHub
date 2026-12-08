"""macOS: the desktop around the app (base.shell).
Skeleton from WP-0; owner: WP-A."""
from ..base import todo
from ..posix.shell import is_admin, open_url  # noqa: F401  (shared with the other POSIX system)

open_path = todo("macos.shell.open_path", "WP-A")
reveal = todo("macos.shell.reveal", "WP-A")
language = todo("macos.shell.language", "WP-A")
system_dark = todo("macos.shell.system_dark", "WP-A")
alert = todo("macos.shell.alert", "WP-A")
confirm = todo("macos.shell.confirm", "WP-A")
