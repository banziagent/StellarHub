"""Windows: files and drives for the Storage Checker (base.fs), handed to engine/storage.py's own calls. scandir() and
restore() are inside bigger functions of storage.py today: WP-B takes them out without changing them. Owner: WP-B."""
from ..base import todo

_TYPES = {2: "removable", 3: "fixed", 4: "network"}


def drives():
    from ...engine import storage
    return storage.drives()


def can_recycle(path):
    from ...engine import storage
    return storage.can_recycle(path)


def trash(path):
    from ...engine import storage
    return storage._shell_delete(path, undo=True)


def drive_type(path):
    import os
    from ...engine import storage
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    if root.startswith("\\\\"):
        return "network"
    try:
        return _TYPES.get(storage._drive_type(root), "other")
    except Exception:  # noqa: BLE001
        return "other"


scandir = todo("windows.fs.scandir", "WP-B")
restore = todo("windows.fs.restore", "WP-B")
