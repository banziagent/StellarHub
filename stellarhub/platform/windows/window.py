"""Windows: how pywebview is driven (base.window): WebView2 (edgechromium), StellarHub's own frame (chrome.py) and the
WinForms form behind window.native. Each function is what app.py and stellarhub/api/*.py have always done, moved here
unchanged. Owner: WP-A."""
GUI = "edgechromium"


def create_kwargs(base):
    return dict(base)


def start_kwargs():
    from ... import config
    return {"gui": GUI, "private_mode": False, "storage_path": config.WEB_DIR}


def after_shown(window, api):
    """Nothing more: on Windows what follows the window's showing belongs to StellarHub's own frame (app.py hands
    pywebview's shown to chrome.py's setup and grants camera and microphone, as it always has)."""
    return None


def zoom(window, factor):
    """Real WebView2 zoom (the same as Ctrl + wheel), not CSS scaling."""
    try:
        form = window.native
        from System import Action  # pythonnet, ships with pywebview

        def apply():
            form.webview.ZoomFactor = factor

        form.Invoke(Action(apply))
        return True
    except Exception:
        return False


def is_minimized(window):
    """The WinForms form's state; None when it cannot be read (no form yet)."""
    try:
        from System.Windows.Forms import FormWindowState
        return window.native.WindowState == FormWindowState.Minimized
    except Exception:
        return None


def keep_on_top(window, on):
    """The widget: a tool window (every virtual desktop, not in Alt+Tab) put back on top every so often while `on`
    (winmgr.keep_topmost: the taskbar jumps in front of everything when touched). keep_on_top(window, False) stops it."""
    from ... import winmgr
    window._sh_keep_top = bool(on)
    if not on:
        return True
    try:
        hwnd = window.native.Handle.ToInt32()
    except Exception:
        return False
    try:
        winmgr.tool_window_style(hwnd)
    except Exception as e:  # noqa: BLE001
        print("widget style:", e)
    winmgr.keep_topmost(hwnd, lambda: getattr(window, "_sh_keep_top", False))
    return True
