"""Windows: the notification-area icon (base.tray) is stellarhub/tray.py's Tray, unchanged. pystray is imported only
when a Tray is made. Owner: WP-A."""


def Tray(api):  # noqa: N802  the interface's name for the class
    from ...tray import Tray as _Tray
    return _Tray(api)
