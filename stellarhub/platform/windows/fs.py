"""Windows: files and drives for the Storage Checker (base.fs), handed to engine/storage.py's own calls. The Storage
Checker itself keeps calling storage.py's code directly (its walker lists folders inline, its Undo reads the Recycle
Bin itself): these are the same calls behind the shared interface, nothing new runs on Windows. Owner: WP-B."""
import os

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


def restore(path):
    """The latest item the Recycle Bin holds from `path` back in its place (storage.restore's own two steps)."""
    from ...engine import storage
    path = os.path.abspath(path)
    best = storage._bin_find(path)
    if not best or os.path.exists(path):
        return False
    return storage._bin_put_back(best, path)


def drive_type(path):
    from ...engine import storage
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    if root.startswith("\\\\"):
        return "network"
    try:
        return _TYPES.get(storage._drive_type(root), "other")
    except Exception:  # noqa: BLE001
        return "other"


def scandir(path):
    """One folder's entries the way storage.py's walker reads them (a buffer of FileFullDirectoryInfo at a time,
    the same rules as os.scandir for long paths and names that end in a space or a dot): junctions and symbolic links
    are not followed (is_link True, is_dir False); OneDrive placeholders, not stored on this disk, are left out, as
    the walker leaves them out. OSError as os.scandir raises it."""
    import ctypes
    from ...engine import storage as S
    create, info, close, invalid, long_ok = S._dir_api()
    ba, buf, pad = S._dir_buffer()
    p = path
    if not long_ok and len(p) + 2 >= 260:
        raise FileNotFoundError(2, "path too long", p)
    q = p if p.endswith("\\") else p + "\\"
    if q[-2:-1] in (" ", ".") and not q.startswith("\\\\?\\"):
        q = "\\\\?\\UNC\\" + q[2:] if q.startswith("\\\\") else "\\\\?\\" + q
    h = create(q, S._LIST_DIRECTORY, 7, None, 3, S._BACKUP_SEMANTICS, None)
    if h == invalid or not h:
        raise ctypes.WinError(ctypes.get_last_error())
    out = []
    try:
        while True:
            if not info(h, S._FULL_DIR_INFO, buf, S._DIR_BUF):
                e = ctypes.get_last_error()
                if e == S._NO_MORE_FILES:
                    break
                raise ctypes.WinError(e)
            o = pad
            while True:
                nxt, ft, size, attrs, nl, tag = S._DIR_ENTRY.unpack_from(ba, o)
                name = ba[o + S._DIR_NAME:o + S._DIR_NAME + nl].decode("utf-16-le", "surrogatepass")
                if name not in (".", ".."):
                    link = bool(attrs & S.REPARSE) and tag in S.LINK_TAGS
                    if attrs & S.FA_DIR:
                        out.append((name, not link, link, 0, S._ft_secs(ft)))
                    elif not attrs & S.FA_CLOUD:
                        out.append((name, False, link, size, S._ft_secs(ft)))
                if not nxt:
                    break
                o += nxt
    finally:
        close(h)
    return out
