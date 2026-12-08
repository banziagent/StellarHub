"""Linux: the tray icon (base.tray): a QSystemTrayIcon with the menu of stellarhub.tray.basic_menu (no panel on Linux
in phase 1), on Qt's own thread. pywebview's Qt backend makes the QApplication inside webview.start(); start() waits
for it (bounded), hands the work to Qt's thread (a small QObject moved there, called through a queued signal: a Qt
object is only touched on its thread) and says whether a tray exists. Under GNOME without the AppIndicator extension
there is none: start() is False, and the app quits when its window closes. Notifications: QSystemTrayIcon.showMessage
(the desktop's notification service), whose click runs on_click. With STELLARHUB_LINUX_GUI=gtk (WebKitGTK) there is
no Qt loop to join: no tray. Owner: WP-A."""
import threading

_BRIDGE = []   # the one QObject on Qt's thread that runs what other threads hand it


def _bridge():
    """call(fn): run fn() on the QApplication's thread, from any thread. None when Qt or its application is missing."""
    if _BRIDGE:
        return _BRIDGE[0]
    from qtpy.QtCore import QCoreApplication, QObject, Signal, Slot
    app = QCoreApplication.instance()
    if app is None:
        return None

    class Bridge(QObject):
        go = Signal(object)

        def __init__(self):
            super().__init__()
            self.go.connect(self._run)

        @Slot(object)
        def _run(self, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                print("tray:", e, flush=True)

        def call(self, fn):
            self.go.emit(fn)

    b = Bridge()
    b.moveToThread(app.thread())   # (made on this thread, which may push it to Qt's: then queued calls run there)
    _BRIDGE.append(b)
    return b


def _wait_for_app(seconds):
    import time
    from qtpy.QtCore import QCoreApplication
    end = time.monotonic() + seconds
    while QCoreApplication.instance() is None:
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


class Tray:
    START_WAIT = 20.0   # s: the QApplication is made in webview.start(); the icon comes after it

    def __init__(self, api):
        self.api = api
        self.icon = None
        self.menu = None
        self.actions = []    # (QAction, (text, action, checked))
        self._click = None   # what a click on the last notification does
        self._stopped = False

    def _call(self, fn):
        b = _bridge()
        if b is None:
            return False
        b.call(fn)
        return True

    # ---- Qt's thread only
    def _make(self, done):
        try:
            from qtpy.QtGui import QIcon, QPixmap
            from qtpy.QtWidgets import QSystemTrayIcon
            from ... import tray as shared
            if self._stopped or not QSystemTrayIcon.isSystemTrayAvailable():
                return
            pm = QPixmap()
            pm.loadFromData(shared.icon_png(64), "PNG")
            icon = QSystemTrayIcon(QIcon(pm))
            icon.setToolTip("StellarHub")
            icon.activated.connect(self._activated)
            icon.messageClicked.connect(self._message_clicked)
            self.icon = icon
            self._build_menu()
            icon.show()
            done["ok"] = True
        except Exception as e:  # noqa: BLE001  no tray: the app goes on without one
            print("tray:", e, flush=True)
        finally:
            done["ev"].set()

    def _build_menu(self):
        from qtpy.QtWidgets import QMenu
        from ... import tray as shared
        from ...i18n import tr
        menu = QMenu()
        self.actions = []
        for entry in shared.basic_menu(self.api):
            if entry is None:
                menu.addSeparator()
                continue
            text, action, checked = entry
            act = menu.addAction(tr(text))
            if checked is not None:
                act.setCheckable(True)
            act.triggered.connect(lambda _=False, fn=action: threading.Thread(target=fn, daemon=True,
                                                                               name="tray-action").start())
            self.actions.append((act, entry))
        menu.aboutToShow.connect(self._update_checks)
        old, self.menu = self.menu, menu
        self.icon.setContextMenu(menu)
        if old is not None:
            old.deleteLater()
        self._update_checks()

    def _update_checks(self):
        for act, (_text, _action, checked) in self.actions:
            if checked is not None:
                try:
                    act.setChecked(bool(checked()))
                except Exception:  # noqa: BLE001
                    pass

    def _activated(self, reason):
        from qtpy.QtWidgets import QSystemTrayIcon
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            threading.Thread(target=self.api.show_main, daemon=True, name="tray-open").start()

    def _message_clicked(self):
        run = self._click
        if run is not None:
            threading.Thread(target=run, daemon=True, name="tray-notify-click").start()

    # ---- any thread
    def start(self):
        if self.icon is not None:
            return True
        from . import window
        if window.GUI != "qt":
            return False
        done = {"ok": False, "ev": threading.Event()}
        try:
            if not _wait_for_app(self.START_WAIT) or not self._call(lambda: self._make(done)):
                return False
        except Exception as e:  # noqa: BLE001  (no Qt: the GTK backend, or PySide6 missing)
            print("tray:", e, flush=True)
            return False
        done["ev"].wait(self.START_WAIT)
        return bool(done["ok"])

    def stop(self):
        self._stopped = True
        icon, self.icon = self.icon, None
        if icon is None:
            return
        try:
            self._call(icon.hide)
        except Exception:  # noqa: BLE001
            pass

    def notify(self, text, title="StellarHub", on_click=None):
        icon = self.icon
        if icon is None:
            return
        self._click = on_click
        try:
            self._call(lambda: icon.showMessage(str(title), str(text)))
        except Exception:  # noqa: BLE001
            pass

    def rebuild(self):
        if self.icon is None:
            return
        try:
            self._call(self._build_menu)
        except Exception:  # noqa: BLE001
            pass

    def refresh(self):
        if self.icon is None:
            return
        try:
            self._call(self._update_checks)
        except Exception:  # noqa: BLE001
            pass
