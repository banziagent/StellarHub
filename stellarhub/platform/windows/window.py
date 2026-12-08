"""Windows: how pywebview is driven (base.window). Today app.py and stellarhub/api/*.py do this themselves (WebView2,
WinForms through window.native, winmgr, chrome.py); WP-A moves the calls behind these functions without changing
what they do. Owner: WP-A."""
from ..base import todo

GUI = "edgechromium"


def create_kwargs(base):
    return dict(base)


def start_kwargs():
    from ... import config
    return {"gui": GUI, "private_mode": False, "storage_path": config.WEB_DIR}


after_shown = todo("windows.window.after_shown", "WP-A")
zoom = todo("windows.window.zoom", "WP-A")
is_minimized = todo("windows.window.is_minimized", "WP-A")
keep_on_top = todo("windows.window.keep_on_top", "WP-A")
