"""The main window's page, loaded later (round 5, light on modest PCs).

Opened with Windows (--tray), StellarHub used to start WebView2 at sign-in and load the whole interface into a window
nobody sees: WebView2's browser, GPU, network and renderer processes, ~90 files, every module's script and its first
frame, all while Windows and the user's other startup programs load too. Now the main window is made as before (the
tray, the freeze detector, the frame and everything that holds the window keep working), but its WebView2 control does
not start: pywebview's EnsureCoreWebView2Async on that one control is held (install / restore, around the window's
creation), and load() lets it go later, when the user opens the window or when the PC is quiet (startup.page_later).
pywebview then goes on exactly as at a normal start: its CoreWebView2InitializationCompleted handler navigates to the
page. Other windows (the tray panel, the widget) are made with WebView2 as before.

The hold is a Python subclass of pywebview's WebView2 class: pywebview calls the method from Python, so the subclass
answers; .NET sees a plain WebView2 control (no .NET type is made)."""
import threading

_state = {"base": None, "module": None, "held": None, "released": False, "made": 0, "ready": []}
_lock = threading.Lock()


def install():
    """Before webview.start(): the next WebView2 control pywebview makes (the main window's, the first) waits for
    load(). True when the hold is in place."""
    try:
        import importlib
        ec = importlib.import_module("webview.platforms.edgechromium")   # (loads pythonnet and WinForms, as webview.start)
    except Exception as e:  # noqa: BLE001  (no pywebview .NET backend: nothing to hold, the page loads as before)
        print("[page] not held:", e, flush=True)
        return False
    base = ec.WebView2

    class HeldWebView2(base):
        def EnsureCoreWebView2Async(self, *args):
            with _lock:
                hold = not _state["released"]
                if hold:
                    _state["held"] = self
            if hold:
                return None
            return base.EnsureCoreWebView2Async(self, *args)

    with _lock:
        _state.update(base=base, module=ec, held=None, released=False)
    ec.WebView2 = HeldWebView2
    return True


def restore():
    """The main window exists (pywebview's before_show): windows made from now on get the plain class."""
    with _lock:
        ec, base = _state["module"], _state["base"]
    if ec is not None and base is not None and ec.WebView2 is not base:
        ec.WebView2 = base


def held():
    """True while the page is held and not loaded yet."""
    return _state["base"] is not None and not _state["released"]


def on_ready(fn):
    """fn() once WebView2 is ready in the main window (its CoreWebView2 exists), on the window's thread."""
    _state["ready"].append(fn)


def load(window):
    """Lets the page load: WebView2 starts in the main window (on its thread) and pywebview navigates as it always does.
    True when it was held and is now on its way (once)."""
    with _lock:
        if _state["released"] or _state["base"] is None:
            return False
        _state["released"] = True
        base = _state["base"]
    restore()
    try:
        from System import Action
        form = window.native
        wv = form.webview

        def ready(sender, args):
            if not args.IsSuccess:
                return
            for fn in list(_state["ready"]):
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    print("[page] ready:", e, flush=True)

        def go():
            try:
                wv.CoreWebView2InitializationCompleted += ready
                window._sh_page_ready = ready   # keep a reference so it is not collected
                base.EnsureCoreWebView2Async(wv, None)
            except Exception as e:  # noqa: BLE001
                print("[page] could not start WebView2:", e, flush=True)
        form.BeginInvoke(Action(go))
        print("[page] loading the interface", flush=True)
        return True
    except Exception as e:  # noqa: BLE001
        print("[page] could not start WebView2:", e, flush=True)
        return False
