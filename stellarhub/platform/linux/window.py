"""Linux: how pywebview is driven (base.window).
Skeleton from WP-0; owner: WP-A."""
import os

from ..base import todo

# Decision D1: Qt (PySide6 + QtWebEngine, the same Chromium as WebView2). STELLARHUB_LINUX_GUI=gtk selects WebKitGTK
# instead (for a CI runner or a distro where Qt is the problem); nothing else should need to know which one runs.
GUI = "gtk" if os.environ.get("STELLARHUB_LINUX_GUI") == "gtk" else "qt"

create_kwargs = todo("linux.window.create_kwargs", "WP-A")
start_kwargs = todo("linux.window.start_kwargs", "WP-A")
after_shown = todo("linux.window.after_shown", "WP-A")
zoom = todo("linux.window.zoom", "WP-A")
is_minimized = todo("linux.window.is_minimized", "WP-A")
keep_on_top = todo("linux.window.keep_on_top", "WP-A")
