"""macOS: the menu-bar icon (base.tray): an NSStatusItem (pyobjc, which pywebview's Cocoa backend brings) with the
menu of stellarhub.tray.basic_menu (no panel on macOS in phase 1). AppKit objects are made and changed on the main
thread only (PyObjCTools.AppHelper.callAfter: the run loop pywebview's webview.start() runs); start() waits for that
(bounded) and says whether the icon is up. Notifications: `osascript display notification` (UNUserNotificationCenter
needs a signed app, phase 3); a click on one cannot be told to the app, so on_click is not run. Owner: WP-A."""
import threading

_TARGET = []   # the Objective-C class whose methods the menu items call (made once per process)


def _target_class():
    if _TARGET:
        return _TARGET[0]
    import objc
    from Foundation import NSObject
    try:
        cls = objc.lookUpClass("StellarHubTrayTarget")
    except objc.nosuchclass_error:
        class StellarHubTrayTarget(NSObject):
            def initWithTray_(self, tray):
                self = objc.super(StellarHubTrayTarget, self).init()
                if self is None:
                    return None
                self.tray = tray
                return self

            def run_(self, sender):
                self.tray._clicked(int(sender.tag()))

            def menuNeedsUpdate_(self, menu):
                self.tray._update_checks()
        cls = StellarHubTrayTarget
    _TARGET.append(cls)
    return cls


class Tray:
    START_WAIT = 15.0   # s: the run loop starts with webview.start(); the icon comes once it runs

    def __init__(self, api):
        self.api = api
        self.item = None
        self.menu = None
        self.target = None
        self.entries = []      # (NSMenuItem, (text, action, checked)) of the menu now
        self._stopped = False

    # ---- main thread only
    def _on_main(self, fn, *args):
        from PyObjCTools import AppHelper
        AppHelper.callAfter(fn, *args)

    def _make(self, done):
        try:
            from AppKit import NSImage, NSStatusBar, NSVariableStatusItemLength
            from Foundation import NSData
            from ... import tray as shared
            if self._stopped:
                return
            item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
            png = shared.icon_png(64)
            img = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(png, len(png)))
            img.setSize_((18, 18))
            button = item.button() if hasattr(item, "button") else None
            if button is not None:
                button.setImage_(img)
                button.setToolTip_("StellarHub")
            else:
                item.setImage_(img)
            self.item = item
            self.target = _target_class().alloc().initWithTray_(self)
            self._build_menu()
            done["ok"] = True
        except Exception as e:  # noqa: BLE001  no menu bar for us: the app goes on without a tray
            print("tray:", e, flush=True)
        finally:
            done["ev"].set()

    def _build_menu(self):
        from AppKit import NSMenu, NSMenuItem
        from ... import tray as shared
        from ...i18n import tr
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        menu.setDelegate_(self.target)
        self.entries = []
        for i, entry in enumerate(shared.basic_menu(self.api)):
            if entry is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(tr(entry[0]), "run:", "")
            mi.setTarget_(self.target)
            mi.setTag_(i)
            menu.addItem_(mi)
            self.entries.append((mi, entry))
        self.menu = menu
        self.item.setMenu_(menu)
        self._update_checks()

    def _update_checks(self):
        for mi, (_text, _action, checked) in self.entries:
            try:
                mi.setState_(1 if checked is not None and checked() else 0)
            except Exception:  # noqa: BLE001
                pass

    def _clicked(self, tag):
        from ... import tray as shared
        items = shared.basic_menu(self.api)
        if 0 <= tag < len(items) and items[tag] is not None:
            threading.Thread(target=items[tag][1], daemon=True, name="tray-action").start()

    # ---- any thread
    def start(self):
        if self.item is not None:
            return True
        done = {"ok": False, "ev": threading.Event()}
        try:
            self._on_main(self._make, done)
        except Exception as e:  # noqa: BLE001  (pyobjc missing)
            print("tray:", e, flush=True)
            return False
        done["ev"].wait(self.START_WAIT)
        return bool(done["ok"])

    def stop(self):
        self._stopped = True
        item = self.item
        self.item = None
        if item is None:
            return

        def remove():
            try:
                from AppKit import NSStatusBar
                NSStatusBar.systemStatusBar().removeStatusItem_(item)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._on_main(remove)
        except Exception:  # noqa: BLE001
            pass

    def notify(self, text, title="StellarHub", on_click=None):
        """A notification from the app (osascript); on_click cannot be told and is not run."""
        import threading
        from . import shell
        lines = ("on run argv", "display notification (item 1 of argv) with title (item 2 of argv)", "end run")
        threading.Thread(target=lambda: shell._osascript(lines, text, title), daemon=True, name="notify").start()

    def rebuild(self):
        """The language changed: the menu is made again with the new texts."""
        if self.item is None:
            return
        try:
            self._on_main(self._build_menu)
        except Exception:  # noqa: BLE001
            pass

    def refresh(self):
        """The widget opened or closed: its check mark (also updated whenever the menu opens)."""
        if self.item is None:
            return
        try:
            self._on_main(self._update_checks)
        except Exception:  # noqa: BLE001
            pass
