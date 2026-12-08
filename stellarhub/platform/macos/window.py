"""macOS: how pywebview is driven (base.window): Cocoa with WKWebView. Phase 1 keeps the system's own title bar (the
traffic lights): no custom frame, no off-screen placement for a start screen (there is none). window.native is the
NSWindow. Owner: WP-A."""
GUI = "cocoa"

# what the Windows window gets and this system does not: StellarHub's own frame, its drag code, the start screen's
# off-screen placement
_DROP = ("easy_drag", "shadow")


def create_kwargs(base):
    kw = {k: v for k, v in dict(base).items() if k not in _DROP}
    kw["frameless"] = False
    for k in ("x", "y"):
        if kw.get(k) is not None and kw[k] <= -10000:
            kw[k] = None
    if not kw.get("hidden"):
        kw.setdefault("maximized", True)   # as on Windows, where the main window opens maximized
    return kw


def start_kwargs():
    from ... import config
    return {"gui": GUI, "private_mode": False, "storage_path": config.WEB_DIR}


def after_shown(window, api):
    return None


def zoom(window, factor):
    return False   # the interface zooms with CSS itself


def is_minimized(window):
    try:
        return bool(window.native.isMiniaturized())
    except Exception:  # noqa: BLE001  (no NSWindow yet)
        return None


def keep_on_top(window, on):
    """pywebview's own on_top (the NSWindow's floating level, set on the main thread)."""
    try:
        window.on_top = bool(on)
        return True
    except Exception:  # noqa: BLE001
        return False
