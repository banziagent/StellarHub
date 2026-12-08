"""Linux: files and drives for the Storage Checker (base.fs). The drives and the listing are the shared POSIX ones;
the bin is the freedesktop.org Trash (the one GNOME Files, Dolphin, Thunar and `gio trash` use, so what StellarHub
sends there shows in the file manager's Trash and can be put back from it too):

  - on the drive of the home folder: $XDG_DATA_HOME/Trash (~/.local/share/Trash);
  - on any other drive: $topdir/.Trash/$uid (when the admin made a shared, sticky .Trash) else $topdir/.Trash-$uid;
  - each item: files/<name> (the item itself, moved with rename: never copied, never deleted) and
    info/<name>.trashinfo ([Trash Info] Path=<url-encoded path> DeletionDate=<local time>), the info file made first
    and with O_EXCL, so two programs never take the same name.

Nothing is ever deleted for good: when the item cannot be renamed into a trash on its own file system, trash()
answers False and the item stays where it was. Owner: WP-B."""
import os
import stat
import time
from urllib.parse import quote, unquote

from ..posix.fs import drives, scandir, can_recycle, drive_type, mount_of, mounts_inside  # noqa: F401  (shared with macOS)


def _uid():
    return getattr(os, "getuid", lambda: 0)()


def home_trash():
    """$XDG_DATA_HOME/Trash (the variable's standard default when unset or not absolute)."""
    base = os.environ.get("XDG_DATA_HOME") or ""
    if not os.path.isabs(base):
        base = os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Trash")


def _ensure(folder):
    for sub in ("", "files", "info"):
        os.makedirs(os.path.join(folder, sub), mode=0o700, exist_ok=True)
    return folder


def _same_device(a, b):
    try:
        return os.lstat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def _topdir_trashes(top, create=False):
    """The trash folders of the drive mounted at `top`, the shared one first; with create, the one to use (made when
    missing). The shared $top/.Trash counts only as the spec says: a real folder (not a link) with the sticky bit."""
    uid = _uid()
    out = []
    shared = os.path.join(top, ".Trash")
    try:
        st = os.lstat(shared)
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_mode & stat.S_ISVTX:
            out.append(os.path.join(shared, str(uid)))
    except OSError:
        pass
    out.append(os.path.join(top, f".Trash-{uid}"))
    if not create:
        return out
    for t in out:
        try:
            return [_ensure(t)]
        except OSError:
            continue
    return []


def _where(path):
    """(trash folder, topdir or None) for `path`: the home trash on the home's drive, else its drive's own."""
    home = home_trash()
    data = os.path.dirname(home)
    try:
        os.makedirs(data, mode=0o700, exist_ok=True)
    except OSError:
        pass
    if _same_device(path, data):
        return _ensure(home), None
    top = mount_of(path)[0]
    made = _topdir_trashes(top, create=True)
    if not made or not _same_device(path, made[0]):
        raise OSError("no trash on this drive")
    return made[0], top


def _info_text(path, top, when):
    shown = os.path.relpath(path, top) if top else path
    return ("[Trash Info]\nPath=%s\nDeletionDate=%s\n"
            % (quote(shown, safe="/"), time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(when))))


def trash(path):
    """base.fs.trash: moved (renamed) into the freedesktop Trash of its own drive with its .trashinfo. True when it is
    gone from its place and in the Trash; False when nothing was done."""
    return put(path)


def put(path, now=None):
    """trash() with the deletion time given (tests)."""
    path = os.path.abspath(path)
    if not os.path.lexists(path):
        return False
    try:
        folder, top = _where(path)
    except OSError:
        return False
    base = os.path.basename(path.rstrip("/")) or "item"
    files, info = os.path.join(folder, "files"), os.path.join(folder, "info")
    text = _info_text(path, top, time.time() if now is None else now).encode("utf-8")
    for n in range(1, 10000):
        name = base if n == 1 else f"{base}.{n}"
        meta = os.path.join(info, name + ".trashinfo")
        if os.path.lexists(os.path.join(files, name)):
            continue
        try:
            fd = os.open(meta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        except OSError:
            return False
        try:
            os.write(fd, text)
        finally:
            os.close(fd)
        try:
            os.rename(path, os.path.join(files, name))
        except OSError:
            try:
                os.remove(meta)
            except OSError:
                pass
            return False
        return True
    return False


def parse_trashinfo(text, top=None):
    """(original absolute path, DeletionDate text) from a .trashinfo's text, or None if it is not one."""
    if "[Trash Info]" not in text:
        return None
    path = date = None
    for line in text.splitlines():
        if line.startswith("Path="):
            path = unquote(line[5:].strip())
        elif line.startswith("DeletionDate="):
            date = line[13:].strip()
    if not path:
        return None
    if not os.path.isabs(path):
        if not top:
            return None
        path = os.path.join(top, path)
    return os.path.normpath(path), date or ""


def _candidates(path):
    """Every trash folder that may hold an item from `path`: the home trash and its drive's own."""
    out = [(home_trash(), None)]
    top = mount_of(path)[0]
    out += [(t, top) for t in _topdir_trashes(top)]
    return out


def find(path):
    """(trashed file, its .trashinfo) of the latest item trashed from original path `path`, or None."""
    want = os.path.normpath(os.path.abspath(path))
    best = None
    for folder, top in _candidates(want):
        info = os.path.join(folder, "info")
        try:
            names = os.listdir(info)
        except OSError:
            continue
        for n in names:
            if not n.endswith(".trashinfo"):
                continue
            meta = os.path.join(info, n)
            try:
                with open(meta, encoding="utf-8", errors="replace") as fh:
                    got = parse_trashinfo(fh.read(), top)
                at = os.path.getmtime(meta)
            except OSError:
                continue
            if not got or got[0] != want:
                continue
            item = os.path.join(folder, "files", n[:-len(".trashinfo")])
            if not os.path.lexists(item):
                continue
            key = (got[1], at)
            if best is None or key > best[0]:
                best = (key, item, meta)
    return best[1:] if best else None


def restore(path):
    """base.fs.restore: the latest item trashed from `path` goes back there (renamed back, its .trashinfo removed).
    False when there is none, or something else is already in its place."""
    path = os.path.abspath(path)
    hit = find(path)
    if not hit or os.path.lexists(path):
        return False
    item, meta = hit
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.rename(item, path)
    except OSError:
        return False
    try:
        os.remove(meta)
    except OSError:
        pass
    return True
