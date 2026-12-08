"""macOS and Linux (shared): files and drives for the Storage Checker (base.fs): the mounted drives (psutil), one
folder's listing (os.scandir + lstat, links never followed), what kind of drive holds a path. The bin itself differs:
linux/fs.py (the freedesktop Trash) and macos/fs.py (NSFileManager / Finder) bring trash() and restore().
Imports nothing POSIX-only at module level: the tests inspect it on Windows too. Owner: WP-B."""
import os
import stat

# File systems that are not a disk a user would scan (pseudo, in memory, images of snaps, containers' layers)
PSEUDO_FS = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "ramfs", "squashfs", "overlay", "overlayfs", "cgroup",
             "cgroup2", "pstore", "bpf", "tracefs", "debugfs", "securityfs", "configfs", "fusectl", "mqueue", "hugetlbfs",
             "autofs", "binfmt_misc", "efivarfs", "nsfs", "rpc_pipefs", "devfs", "fdesc", "nullfs", "iso9660", "udf",
             "fuse.portal", "fuse.gvfsd-fuse", "fuse.snapfuse", "fuse.lxcfs", "fuse.appimagefuse", "zram"}
NETWORK_FS = {"nfs", "nfs4", "cifs", "smb", "smbfs", "smb3", "afpfs", "webdav", "ncpfs", "9p", "fuse.sshfs", "sshfs",
              "davfs", "fuse.davfs2", "fuse.rclone", "afs", "ceph", "glusterfs", "fuse.glusterfs", "lustre"}
# Mount points that belong to the system, not to the user: never offered as a drive (the root "/" is, as the system's)
SYSTEM_MOUNTS = ("/boot", "/efi", "/snap", "/var/lib/snapd", "/var/lib/docker", "/var/lib/containers", "/proc", "/sys",
                 "/dev", "/run/user", "/System/Volumes", "/private/var/vm", "/Library/Developer/CoreSimulator")
REMOVABLE_ROOTS = ("/media/", "/run/media/", "/mnt/", "/Volumes/")


def _under(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def _partitions(all_=False):
    try:
        import psutil
        return psutil.disk_partitions(all=all_)
    except Exception:  # noqa: BLE001  no psutil answer: no drives, never an error
        return []


def _skip(mount, fstype):
    fstype = (fstype or "").lower()
    if fstype in PSEUDO_FS or fstype.startswith("fuse.snap") or not mount:
        return True
    return mount != "/" and any(_under(mount, r) for r in SYSTEM_MOUNTS)


def _removable_block(device):
    """Linux: /sys/block/<disk>/removable for the disk under /dev/<partition> (1 for USB sticks, card readers)."""
    name = os.path.basename(device or "")
    if not name:
        return False
    try:
        real = os.path.realpath(os.path.join("/sys/class/block", name))
        for d in (real, os.path.dirname(real)):
            p = os.path.join(d, "removable")
            if os.path.isfile(p):
                with open(p, encoding="ascii") as fh:
                    return fh.read().strip() == "1"
    except OSError:
        pass
    return False


def _labels():
    """Linux: {device path: volume label} from /dev/disk/by-label (udev); {} elsewhere."""
    out = {}
    folder = "/dev/disk/by-label"
    try:
        for n in os.listdir(folder):
            out[os.path.realpath(os.path.join(folder, n))] = udev_unescape(n)
    except OSError:
        pass
    return out


def udev_unescape(name):
    """udev writes unsafe bytes of a label as \\xHH ("My\\x20Disk"): the label as the user typed it."""
    import re
    raw = re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]), name.encode("utf-8", "surrogateescape"))
    return raw.decode("utf-8", "replace")


def drives():
    """base.fs.drives: the mounted file systems a user would scan, the system's ("/") first."""
    import psutil
    out, seen = [], set()
    labels = _labels()
    for p in _partitions():
        mount = p.mountpoint
        if mount in seen or _skip(mount, p.fstype):
            continue
        try:
            du = psutil.disk_usage(mount)
        except OSError:
            continue
        if not du.total:
            continue
        seen.add(mount)
        system = mount == "/"
        removable = not system and (any(mount.startswith(r) for r in REMOVABLE_ROOTS) or _removable_block(p.device))
        label = labels.get(os.path.realpath(p.device) if p.device.startswith("/") else p.device, "")
        if not label and mount.startswith("/Volumes/"):
            label = os.path.basename(mount)
        out.append({"root": mount, "letter": mount if system else os.path.basename(mount.rstrip("/")) or mount,
                    "label": label, "fs": p.fstype, "total": du.total, "free": du.free, "used": du.total - du.free,
                    "removable": bool(removable), "system": system})
    out.sort(key=lambda d: (not d["system"], d["removable"], d["root"]))
    return out


def scandir(path):
    """base.fs.scandir: one folder's entries; symbolic links are never followed (is_link True, is_dir False, their
    own size). A folder's size is 0; sockets, pipes and devices count as files of their lstat size."""
    out = []
    with os.scandir(path) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            mode = st.st_mode
            link = stat.S_ISLNK(mode)
            is_dir = not link and stat.S_ISDIR(mode)
            out.append((e.name, is_dir, link, 0 if is_dir else st.st_size, st.st_mtime))
    return out


def mount_of(path, parts=None):
    """(mount point, fstype, device) of the file system that holds `path` (the longest mount point above it)."""
    path = os.path.abspath(path)
    best = ("/", "", "")
    for p in (_partitions(True) if parts is None else parts):
        m = p.mountpoint
        if m and _under(path, m) and len(m) >= len(best[0]):
            best = (m, p.fstype or "", p.device or "")
    return best


def mounts_inside(root, parts=None):
    """The other file systems mounted somewhere below `root` (a whole-drive scan stops at them, like du -x)."""
    root = os.path.abspath(root)
    out = set()
    for p in (_partitions(True) if parts is None else parts):
        m = p.mountpoint
        if m and m != root and _under(m, root):
            out.add(m)
    return out


def drive_type(path):
    """base.fs.drive_type."""
    mount, fstype, device = mount_of(path)
    fstype = fstype.lower()
    if fstype in NETWORK_FS or fstype.startswith(("nfs", "fuse.sshfs", "cifs", "smb")):
        return "network"
    if fstype in PSEUDO_FS:
        return "other"
    if mount != "/" and (any(mount.startswith(r) for r in REMOVABLE_ROOTS) or _removable_block(device)):
        return "removable"
    return "fixed"


def can_recycle(path):
    """base.fs.can_recycle: a local file system the bin can take it on. The freedesktop Trash and the macOS Trash have
    no size limit; a network share or a pseudo file system has no bin ("drive")."""
    if drive_type(path) in ("network", "other"):
        return False, "drive"
    return True, ""
