"""Read an NTFS volume's Master File Table (MFT) directly, the way WizTree does.

Walking folders asks Windows about every directory one by one (open, list, close): with millions of files
that takes minutes. The MFT already holds one record per file and folder (name, parent folder, size, dates),
so reading it sequentially from the raw volume (\\\\.\\C:) and parsing it is much faster. Parsing is the
slow part in Python, so the MFT is split into ranges that several worker processes parse in parallel.
It needs administrator rights (raw volume access) and only works on NTFS; storage.py falls back to the
folder walker otherwise. Everything here is READ-ONLY.

Format notes (as used by analyzeMFT, ntfs-core, go-ntfs and the NTFS documentation):
- Boot sector: bytes/sector @0x0B, sectors/cluster @0x0D, MFT start cluster @0x30, record size @0x40.
- Each FILE record (usually 1024 bytes) is protected by an "update sequence": the last 2 bytes of every
  sector were replaced by a check value and must be restored ("fixup") before the record is read.
- Record header: flags @0x16 (1 = in use, 2 = directory), first attribute @0x14, base record @0x20
  (non-zero for extension records, whose attributes belong to that base record).
- Attributes: 0x10 $STANDARD_INFORMATION (dates, file attributes), 0x30 $FILE_NAME (parent folder and name;
  there can be a DOS 8.3 name and several hard links), 0x80 $DATA (the unnamed one is the file content; when
  it lives outside the record, its real and allocated sizes are in the attribute header), 0x20 attribute list.
Known traps handled: torn records (fixup mismatch) are skipped; hard links are counted once (first name);
DOS 8.3 names are replaced by the long name; a big fragmented file's size is in the piece of its $DATA that
starts at VCN 0, wherever that piece sits (base or extension record: every record is read, so its attribute list
isn't needed); the MFT itself can be fragmented (its own data runs are followed, also when they no longer fit in
record 0 and continue in extension records listed by its $ATTRIBUTE_LIST, see _mft_pieces); OneDrive placeholders
(offline / recall flags) are marked.
"""
import os
import struct
import time
from array import array
from bisect import bisect_right

U16 = struct.Struct("<H").unpack_from
U32 = struct.Struct("<I").unpack_from
U64 = struct.Struct("<Q").unpack_from
I64 = struct.Struct("<q").unpack_from
ATTR_HDR = struct.Struct("<II").unpack_from
# What parse_range reads, a few fields per call (one call costs about as much as one field):
# record header: signature, update sequence offset and count, first attribute, flags, base record
REC_HDR = struct.Struct("<IHH12xHH8xQ").unpack_from
# attribute header: type, length, non-resident, name length, and for a resident one its value's length and offset
ATTR = struct.Struct("<IIBB6xIH").unpack_from
# non-resident attribute: flags (compressed / sparse), first VCN, allocated size, real size
NONRES = struct.Struct("<12xH2xQ16xQQ").unpack_from
# $STANDARD_INFORMATION value: modified time, file attributes; $FILE_NAME value: parent, name length, namespace
STD_INFO = struct.Struct("<8xQ16xI").unpack_from
FILE_NAME = struct.Struct("<Q56xBB").unpack_from
FILE_SIG = 0x454C4946                # b"FILE"
REF_MASK = 0xFFFFFFFFFFFF            # the low 48 bits of a file reference are the record number
EPOCH = 116444736000000000           # FILETIME of 1970-01-01

F_USED, F_DIR, F_REPARSE, F_NAMED, F_CLOUD, F_NOTLINK = 1, 2, 4, 8, 16, 32
FA_REPARSE = 0x400
LINK_TAGS = (0xA0000003, 0xA000000C)      # junction / mount point, symbolic link: never followed
# A reparse point is only a "link" when its tag is one of LINK_TAGS. OneDrive folders, deduplicated files and
# app-execution aliases are reparse points too but hold real data, so they are counted (F_NOTLINK).
# offline / recall on data access: OneDrive files that are not stored on this disk. 0x40000 (recall on open in
# Win32 listings) is NOT used: on disk that bit means "has extended attributes", set on many system files.
FA_CLOUD = 0x1000 | 0x400000
ROOT = 5                                  # record number of the root folder
KEEP_NAME_BYTES = 1024 * 1024             # same threshold as storage.FILE_MIN: smaller files are grouped there
_KEEP = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log.tmp"}
MAX_CLUSTER = 2 * 1024 * 1024             # the biggest cluster NTFS formats (Windows 10 1709 and later)
MAX_PIECES = 16384                        # MFT data pieces in its attribute list (each maps ~200 fragments)
MAX_PASSES = 64                           # bootstrap passes over them (a real MFT needs one or two)
MAX_SIZE = (1 << 63) - 1                  # what the size arrays hold; a bigger size can only be a damaged record
STALL_SECS = 120                          # the readers made no progress this long: something is wrong, use the walker


class NotAvailable(Exception):
    """The MFT can't be read here (no admin rights, not NTFS, unexpected layout): use the folder walker."""


class NotNtfs(NotAvailable):
    """The volume is not NTFS (FAT32, exFAT, ReFS...): there the folder walker is the normal way, not a fallback."""


def _open(volume):
    path = "\\\\.\\" + volume.rstrip("\\")
    try:
        return open(path, "rb", buffering=0)
    except PermissionError:
        raise NotAvailable("administrator rights are needed to read the file table")
    except OSError as e:
        raise NotAvailable(str(e))


def _boot(f):
    b = bytearray(4096)     # a raw volume only reads whole sectors: 4K-native disks fail with 512 bytes
    f.seek(0)
    f.readinto(b)
    if b[3:11] != b"NTFS    ":
        raise NotNtfs("not an NTFS volume")
    sector = U16(b, 0x0B)[0]
    spc = b[0x0D]
    if sector not in (512, 1024, 2048, 4096) or not spc or 0x80 < spc < 0xF4:
        raise NotAvailable("unexpected sector or cluster size")
    cluster = sector * (spc if spc <= 0x80 else 1 << (256 - spc))
    if cluster & (cluster - 1) or cluster > MAX_CLUSTER:
        raise NotAvailable("unexpected cluster size")
    mft_lcn = I64(b, 0x30)[0]
    c = b[0x40] if b[0x40] < 0x80 else b[0x40] - 256
    rec = c * cluster if c > 0 else 1 << -c
    return sector, cluster, mft_lcn, rec


def _fixup(b, off, rec, sector=512):
    """Restore the last 2 bytes of each 512-byte stride of the record. False if the record is torn (being written).
    The stride is always 512 bytes, whatever the disk's sector size: on a 4K-native disk a 1 KB record still has
    two strides (using the 4096-byte sector skipped every fixup there and left check values inside the record)."""
    usa = U16(b, off + 4)[0]
    n = U16(b, off + 6)[0]
    if usa < 0x28 or usa + 2 * n > rec or n < 2:
        return False
    usn = b[off + usa:off + usa + 2]
    for i in range(1, n):
        p = off + i * 512 - 2
        if p + 2 > off + rec:
            break
        if b[p:p + 2] != usn:
            return False
        q = off + usa + 2 * i
        b[p:p + 2] = b[q:q + 2]
    return True


def _runs(b, a, end=None):
    """Data runs of a non-resident attribute: [(first cluster or None if sparse, number of clusters)].
    Each attribute record's runs start from cluster 0 (the first one is absolute, the rest relative to it).
    With `end` (the end of the record), a run list that runs past it or is malformed raises NotAvailable."""
    lim = len(b) if end is None else end
    if a + 0x40 > lim:
        raise NotAvailable("a non-resident attribute header runs past its record")
    p = a + U16(b, a + 0x20)[0]
    out, lcn = [], 0
    while True:
        if p >= lim:
            raise NotAvailable("a data run list runs past its record")
        h = b[p]
        if h == 0:
            break
        ln, lo = h & 0x0F, h >> 4
        if not ln or ln > 8 or lo > 8 or p + 1 + ln + lo > lim:
            raise NotAvailable("a data run list is malformed")
        length = int.from_bytes(b[p + 1:p + 1 + ln], "little")
        if lo:
            lcn += int.from_bytes(b[p + 1 + ln:p + 1 + ln + lo], "little", signed=True)
            out.append((lcn, length))
        else:
            out.append((None, length))
        p += 1 + ln + lo
    return out


def _attrs(b, off, rec):
    """(offset, type) of each attribute of the record at `off`, stopping at the end marker or a damaged header."""
    a, end = off + U16(b, off + 0x14)[0], off + rec
    while a + 16 <= end:
        t, ln = ATTR_HDR(b, a)
        if t == 0xFFFFFFFF or ln < 16 or a + ln > end:
            break
        yield a, t
        a += ln


def _piece(b, a, end, total):
    """One piece of the MFT's $DATA: (first VCN, last VCN, runs), checked: its runs cover exactly its VCNs and each
    one lies inside the volume (`total` clusters), before anything is read through it."""
    runs = _runs(b, a, end)
    low, high = U64(b, a + 0x10)[0], U64(b, a + 0x18)[0]
    if high < low or sum(n for _, n in runs) != high - low + 1:
        raise NotAvailable(f"the MFT data piece at VCN {low} does not cover its own clusters")
    for lcn, n in runs:
        if lcn is None or lcn < 1 or lcn + n > total:
            raise NotAvailable("an MFT run lies outside the volume")
    return low, high, runs


def _data_piece(b, off, rec, vcn):
    """The unnamed non-resident $DATA piece of the record at `off` that starts at `vcn`, or None."""
    for a, t in _attrs(b, off, rec):
        if t == 0x80 and b[a + 9] == 0 and b[a + 8] and U64(b, a + 0x10)[0] == vcn:
            return a
    return None


def _read(f, pos, size):
    b = bytearray(size)
    f.seek(pos)
    got = f.readinto(b)
    if got != size:
        raise NotAvailable("the volume ended before the MFT did")
    return b


def _alist_value(f, b, a, rec, cluster, total):
    """The bytes of record 0's $ATTRIBUTE_LIST: inside the record, or in clusters of its own when it is big."""
    end = a + U32(b, a + 4)[0]            # _attrs checked that the attribute fits in its record
    if not b[a + 8]:
        if a + 0x18 > end:
            raise NotAvailable("the MFT's attribute list runs past its record")
        size, at = U32(b, a + 0x10)[0], a + U16(b, a + 0x14)[0]
        if at + size > end:
            raise NotAvailable("the MFT's attribute list runs past its record")
        return bytes(b[at:at + size])
    runs = _runs(b, a, end)
    size = U64(b, a + 0x30)[0]
    if size > 4 * 1024 * 1024:      # each entry is ~32 bytes: even a hugely fragmented MFT needs far less
        raise NotAvailable("the MFT's attribute list is implausibly big")
    out = bytearray()
    for lcn, n in runs:
        if lcn is None or lcn < 1 or lcn + n > total:
            raise NotAvailable("the MFT's attribute list lies outside the volume")
        n = min(n, -(-(size - len(out)) // cluster))    # only the clusters that hold the list, whatever a run says
        out += _read(f, lcn * cluster, n * cluster)
        if len(out) >= size:
            break
    if len(out) < size:
        raise NotAvailable("the MFT's attribute list is shorter than it says")
    return bytes(out[:size])


def _alist_entries(v):
    """(type, name length, first VCN, record number, full file reference) of each attribute list entry."""
    out, p = [], 0
    while p + 0x1A <= len(v):
        t, ln = U32(v, p)[0], U16(v, p + 4)[0]
        if t == 0xFFFFFFFF or ln == 0:
            break
        if ln < 0x1A or p + ln > len(v):
            raise NotAvailable("the MFT's attribute list is damaged")
        ref = U64(v, p + 0x10)[0]
        out.append((t, v[p + 6], U64(v, p + 8)[0], ref & REF_MASK, ref))
        p += ln
    return out


class _Map:
    """Where each known cluster of the MFT sits on the volume, from the pieces known so far: the runs sorted by the
    VCN they start at, so a lookup is a bisection however many pieces and runs there are."""

    def __init__(self):
        self.starts, self.runs = [], []          # VCN where each run starts; (that VCN, LCN, clusters)

    def add(self, piece):
        v = piece[0]
        for lcn, n in piece[2]:
            i = bisect_right(self.starts, v)
            self.starts.insert(i, v)
            self.runs.insert(i, (v, lcn, n))
            v += n

    def lcn(self, vcn):
        """Cluster of the volume that holds cluster `vcn` of the MFT (None if not known yet)."""
        i = bisect_right(self.starts, vcn) - 1
        if i < 0:
            return None
        v, lcn, n = self.runs[i]
        return lcn + vcn - v if vcn < v + n and lcn is not None else None


def _mft_record(f, known, r, rec, sector, cluster):
    """Record r of the MFT read through the pieces known so far (a _Map; fixups applied), or None if it is not
    mapped yet."""
    start = r * rec
    c0, c1 = start // cluster, (start + rec - 1) // cluster
    lcns = [known.lcn(v) for v in range(c0, c1 + 1)]
    if None in lcns:
        return None
    buf = bytearray()
    for lcn in lcns:
        buf += _read(f, lcn * cluster, cluster)
    o = start - c0 * cluster
    b = bytearray(buf[o:o + rec])
    if b[0:4] != b"FILE" or not U16(b, 0x16)[0] & 1 or not _fixup(b, 0, rec, sector):
        raise NotAvailable(f"MFT extension record {r} is not readable")
    if U16(b, 4)[0] >= 0x30 and U32(b, 0x2C)[0] != r & 0xFFFFFFFF:
        raise NotAvailable(f"MFT extension record {r} says it is another record")
    return b


def _mft_pieces(f, b, alist, first, rec, sector, cluster, total, real):
    """All pieces of the MFT's own $DATA when record 0 carries an attribute list (a very fragmented MFT: its run
    list did not fit in record 0, the rest sits in extension records, which are records of the MFT itself).
    Bootstrap: the piece in record 0 (VCN 0..) maps the start of the MFT; every extension record that it maps is
    read, which can map more of the MFT, until every piece is known. Anything unexpected raises NotAvailable."""
    entries = _alist_entries(_alist_value(f, b, alist, rec, cluster, total))
    wanted = sorted({(vcn, r, ref) for t, nl, vcn, r, ref in entries if t == 0x80 and nl == 0})
    if not wanted or wanted[0][:2] != (0, 0):
        raise NotAvailable("the MFT's attribute list does not start its data in record 0")
    if len({vcn for vcn, _, _ in wanted}) != len(wanted):
        raise NotAvailable("the MFT's attribute list names one data piece twice")
    if len(wanted) > MAX_PIECES:
        raise NotAvailable("the MFT's attribute list names implausibly many data pieces")
    pieces, cache = {0: first}, {0: b}
    known = _Map()
    known.add(first)
    pending = wanted[1:]
    passes = 0
    while pending:
        passes += 1
        if passes > MAX_PASSES:
            raise NotAvailable("the MFT's run list takes implausibly many steps to follow")
        rest = []
        for vcn, r, ref in pending:
            if r == 0 or r * rec >= real:
                raise NotAvailable(f"the MFT's attribute list points to an impossible record ({r})")
            rb = cache.get(r)
            if rb is None:
                rb = _mft_record(f, known, r, rec, sector, cluster)
                if rb is None:
                    rest.append((vcn, r, ref))
                    continue
                base = U64(rb, 0x20)[0]
                if base & REF_MASK != 0 or base == 0:
                    raise NotAvailable(f"MFT extension record {r} does not belong to the MFT")
                if ref >> 48 and U16(rb, 0x10)[0] != ref >> 48:
                    raise NotAvailable(f"MFT extension record {r} was reused (sequence number changed)")
                cache[r] = rb
            a = _data_piece(rb, 0, rec, vcn)
            if a is None:
                raise NotAvailable(f"MFT extension record {r} lacks the data piece at VCN {vcn}")
            pieces[vcn] = _piece(rb, a, rec, total)
            known.add(pieces[vcn])
        if len(rest) == len(pending):
            raise NotAvailable("part of the MFT's run list sits in records the known part of the MFT doesn't reach")
        pending = rest
    return [pieces[v] for v in sorted(pieces)]


def _merge(pieces, cluster, alloc, real, total):
    """One run list from the pieces (ordered by VCN), checked: no gap or overlap between pieces, the clusters add
    up to the allocated size, the sizes are sane and every run lies inside the volume without overlapping another."""
    runs, nxt = [], 0
    for low, high, rs in pieces:
        if low != nxt:
            raise NotAvailable("the MFT's data pieces leave a gap or overlap")
        runs += rs
        nxt = high + 1
    if nxt * cluster != alloc or real > alloc or real == 0:
        raise NotAvailable("the MFT's runs don't add up to its allocated size")
    spans = []
    for lcn, n in runs:
        if lcn is None:
            continue
        if lcn < 1 or lcn + n > total:
            raise NotAvailable("an MFT run lies outside the volume")
        spans.append((lcn, lcn + n))
    spans.sort()
    for (_, e0), (s1, _) in zip(spans, spans[1:]):
        if s1 < e0:
            raise NotAvailable("two MFT runs overlap")
    return runs


def layout(volume):
    """Geometry of the volume and where the MFT lives (it can be fragmented): a picklable dict."""
    with _open(volume) as f:
        return _layout(f, volume)


def _layout(f, volume):
    sector, cluster, mft_lcn, rec = _boot(f)
    if rec < 256 or rec > 65536 or rec & (rec - 1) or not cluster:
        raise NotAvailable("unexpected file record size")
    boot = _read(f, 0, 4096)
    total = U64(boot, 0x28)[0] * sector // cluster       # clusters in the volume
    if not 0 < mft_lcn < total:
        raise NotAvailable("the boot sector puts the MFT outside the volume")
    span = -(-max(rec, sector) // cluster) * cluster      # whole clusters: a raw volume only reads whole sectors
    b = _read(f, mft_lcn * cluster, span)
    if b[0:4] != b"FILE" or not _fixup(b, 0, rec, sector):
        raise NotAvailable("the first MFT record is not readable")
    alist = data0 = None
    for a, t in _attrs(b, 0, rec):
        if t == 0x20 and alist is None:
            alist = a
        elif t == 0x80 and b[a + 9] == 0 and b[a + 8] and data0 is None:
            data0 = a
    if data0 is None:
        raise NotAvailable("the MFT has no data attribute")
    first = _piece(b, data0, rec, total)
    if first[0] != 0:
        raise NotAvailable("record 0 does not hold the start of the MFT's runs")
    alloc, real = U64(b, data0 + 0x28)[0], U64(b, data0 + 0x30)[0]
    pieces = [first]
    if alist is not None:
        pieces = _mft_pieces(f, b, alist, first, rec, sector, cluster, total, real)
    runs = _merge(pieces, cluster, alloc, real, total)
    return {"volume": volume, "sector": sector, "cluster": cluster, "rec": rec, "n": real // rec, "runs": runs,
            "pieces": len(pieces), "bytes": total * cluster}


def _segments(lay, r0, r1):
    """Disk pieces [(byte offset, bytes, first record)] that hold records r0..r1-1 (sparse parts skipped)."""
    rec, cl = lay["rec"], lay["cluster"]
    # Counted in bytes of the MFT, not in whole records per run: with clusters smaller than a record (512-byte clusters,
    # 1 KB records) a run can end in the middle of a record, and rounding each run down shifted the number of every
    # later record (wrong parents, wrong names). A record split between two runs is the only one left out.
    out, start = [], 0          # start: where this run begins inside the MFT, in bytes
    for lcn, clen in lay["runs"]:
        end = start + clen * cl
        a = max(r0, -(-start // rec))       # first record that begins inside this run
        b = min(r1, end // rec)             # one past the last record that ends inside it
        if a < b and lcn is not None:
            out.append((lcn * cl + a * rec - start, (b - a) * rec, a))
        start = end
        if start >= r1 * rec:
            break
    return out


_counter = None


def _init_worker(counter):
    global _counter
    _counter = counter


def _chunks(f, lay, r0, r1, chunk):
    """(buffer, bytes read, number of its first record) for each read of records r0..r1-1, in order. A helper thread
    reads the next piece while the caller parses this one (two buffers: a buffer is read again only once the caller
    has asked for the next one), so the disk and the parser work at the same time. The reads are the ones a plain
    loop would make: same positions, same sizes, and a piece the volume ends early stops its run as before."""
    import queue
    import threading
    rec = lay["rec"]
    free, full = queue.Queue(), queue.Queue()
    for _ in range(2):
        free.put(bytearray(chunk))
    stop = threading.Event()

    def reader():
        try:
            for pos, nbytes, first in _segments(lay, r0, r1):
                recno = first
                while nbytes > 0 and not stop.is_set():
                    want = min(chunk, nbytes)
                    buf = free.get()
                    if buf is None:
                        return
                    f.seek(pos)
                    got = f.readinto(memoryview(buf)[:want])
                    if not got:
                        free.put(buf)
                        break
                    pos += got
                    nbytes -= got
                    full.put((buf, got, recno))
                    recno += max(0, (got - rec) // rec + 1)
            full.put(None)
        except BaseException as e:      # handed to the caller, raised there
            full.put(e)

    t = threading.Thread(target=reader, daemon=True, name="mft-read")
    t.start()
    try:
        while True:
            item = full.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
            free.put(item[0])
    finally:
        stop.set()
        free.put(None)
        t.join()


def parse_range(lay, r0, r1, chunk_mb=8):
    """Parse records r0..r1-1. Returns compact bytes (picklable, cheap to send between processes):
    (r0, r1, flags, parent, size, alloc, mtime, ext, exts, names, foreign), where ext holds indexes into this
    range's own 'exts' list and 'foreign' lists updates for base records outside the range."""
    m = r1 - r0
    rec = lay["rec"]
    flags = bytearray(m)
    parent = array("q", bytes(8 * m))
    size = array("q", bytes(8 * m))
    alloc = array("q", bytes(8 * m))
    mtime = array("I", bytes(4 * m))
    ext = array("H", bytes(2 * m))
    names, ext_ix, exts = {}, {"": 0}, [""]
    foreign = {}                                    # base record -> [flags, parent, size (-1: none), alloc, mtime, name]
    vol = lay.get("bytes") or MAX_SIZE              # no size on disk can be bigger than the volume
    chunk = max(rec, chunk_mb * 1024 * 1024 // rec * rec)
    with _open(lay["volume"]) as f:
        for buf, got, recno in _chunks(f, lay, r0, r1, chunk):
            for off in range(0, got - rec + 1, rec):
                r = recno
                recno += 1
                magic, usa, nu, aoff, fl, braw = REC_HDR(buf, off)
                if magic != FILE_SIG or not fl & 1:
                    continue
                # the update sequence (_fixup, written out here: it runs for every record)
                if usa < 0x28 or usa + 2 * nu > rec or nu < 2:
                    continue
                end = off + rec
                u = off + usa
                usn = U16(buf, u)[0]
                if nu == 3 and rec == 1024:                 # 1 KB records: two 512-byte strides
                    if U16(buf, off + 510)[0] != usn or U16(buf, off + 1022)[0] != usn:
                        continue
                    buf[off + 510:off + 512] = buf[u + 2:u + 4]
                    buf[off + 1022:off + 1024] = buf[u + 4:u + 6]
                else:
                    torn = False
                    p = off + 510
                    for i in range(1, nu):
                        if p + 2 > end:
                            break
                        if U16(buf, p)[0] != usn:
                            torn = True
                            break
                        buf[p:p + 2] = buf[u + 2 * i:u + 2 * i + 2]
                        p += 512
                    if torn:
                        continue
                # an extension record of the MFT itself points to record 0: its base field is non-zero only
                # through the sequence number, and it must not pass for a base record of its own
                base = braw != 0
                tgt = braw & REF_MASK if base else r
                local = r0 <= tgt < r1
                li = tgt - r0
                fw = None
                if not local:
                    fw = foreign.get(tgt)
                    if fw is None:
                        fw = foreign[tgt] = [0, 0, -1, 0, 0, None]
                if not base and local:
                    flags[li] |= F_USED | (F_DIR if fl & 2 else 0)
                a = off + aoff
                name = None
                pref = 0
                pnt = 0
                has_list = False
                sz = -1
                al = 0
                mt = 0
                fa = 0
                notlink = 0
                # Every offset and length below comes from the disk: a value is only read when it lies inside
                # its own attribute, and a size that can't be true is ignored (a damaged record never moves a
                # read into the next record, never stops the scan and never adds an impossible size).
                while a + 0x18 <= end:
                    t, ln, nonres, nmlen, vl, vo = ATTR(buf, a)
                    if t == 0xFFFFFFFF or ln < 0x18 or a + ln > end:
                        break
                    if t == 0x30:
                        if not nonres and vo + 0x42 <= ln:
                            c = a + vo
                            pr, nl, ns = FILE_NAME(buf, c)
                            if nl and vo + vl <= ln and 0x42 + 2 * nl <= vl:
                                # the first name wins (hard links count once); a long name replaces a DOS 8.3 one
                                if name is None or (pref == 2 and ns != 2):
                                    name = buf[c + 0x42:c + 0x42 + 2 * nl].decode("utf-16-le", "replace")
                                    pref = ns
                                    pnt = pr & REF_MASK
                    elif t == 0x80:
                        if nonres:                                 # non-resident: sizes in the header
                            if ln >= 0x40:
                                cf, low, dal, dsz = NONRES(buf, a)
                                if low == 0:                       # the first piece holds them
                                    # sparse or compressed: what really sits on the disk is the compressed size
                                    if cf & 0x80FF:
                                        disk = U64(buf, a + 0x40)[0] if ln >= 0x48 else -1
                                    else:
                                        disk = dal
                                    if 0 <= disk <= vol and dsz <= dal <= MAX_SIZE and disk <= dal:
                                        al += disk         # every stream takes room on the disk...
                                        if nmlen == 0:
                                            sz = dsz       # ...the unnamed one is the file's content
                        elif nmlen == 0:
                            if vo + vl <= ln:
                                sz = vl
                    elif t == 0x10:
                        if not nonres and vl >= 0x24 and vo + vl <= ln:
                            ft, fa = STD_INFO(buf, a + vo)
                            if ft > EPOCH:
                                mt = min(0xFFFFFFFF, (ft - EPOCH) // 10_000_000)
                    elif t == 0x20:
                        has_list = True
                    elif t == 0xC0:
                        if not nonres and vl >= 4 and vo + vl <= ln and U32(buf, a + vo)[0] not in LINK_TAGS:
                            notlink = F_NOTLINK
                    a += ln
                xf = (F_REPARSE if fa & FA_REPARSE else 0) | (F_CLOUD if fa & FA_CLOUD else 0) | notlink
                if local:
                    if xf:
                        flags[li] |= xf
                    if sz >= 0:
                        size[li] = sz
                    if al:
                        alloc[li] += al
                    if mt:
                        mtime[li] = mt
                    # the base record's name wins; an extension record's name (another hard link) only
                    # fills in when the base had none, so a file always lands in the same folder
                    if name is not None and (not base or not flags[li] & F_NAMED):
                        parent[li] = pnt
                        flags[li] |= F_NAMED
                    else:
                        name = None
                else:
                    fw[0] |= xf
                    if sz >= 0:
                        fw[2] = sz
                    fw[3] += al
                    if mt:
                        fw[4] = mt
                    if name is not None and fw[5] is None:
                        fw[1], fw[5] = pnt, name
                if name is not None and local:
                    dot = name.rfind(".")
                    e = name[dot + 1:].lower() if dot > 0 else ""
                    ix = ext_ix.get(e)
                    if ix is None:
                        ix = len(exts)
                        if ix < 65535:
                            ext_ix[e] = ix
                            exts.append(e)
                        else:
                            ix = 0
                    ext[li] = ix
                    # names are only kept where needed later: folders, big files, files whose size may
                    # still arrive in an extension record, and system files
                    if fl & 2 or has_list or size[li] >= KEEP_NAME_BYTES or name[0] == "$" or (
                            (e == "sys" or e == "tmp") and name.lower() in _KEEP):
                        names[tgt] = name
            if _counter is not None:
                with _counter.get_lock():
                    _counter.value += got // rec
    return (r0, r1, bytes(flags), parent.tobytes(), size.tobytes(), alloc.tobytes(), mtime.tobytes(), ext.tobytes(),
            exts, names, foreign)


def read(volume, progress=None, cancelled=None, workers=None):
    """Read and parse the whole MFT of `volume` ("C:") using several processes.

    Returns a dict of arrays indexed by record number: flags (F_*; is_link() tells junctions/symlinks), parent, size (logical bytes), alloc (bytes
    on disk), mtime (unix seconds), ext (index into 'exts'), 'names' {record: name} (folders, big files, system
    files), 'exts', 'n'. None if cancelled. Raises NotAvailable if it can't be read here.
    progress(fraction, records_done) is called while it works."""
    lay = layout(volume)
    n = lay["n"]
    if workers is None:
        workers = max(2, min(8, (os.cpu_count() or 4) // 2))
    parts = []
    if workers > 1 and n > 200_000:
        import multiprocessing as mp
        ctx = mp.get_context("spawn")
        counter = ctx.Value("q", 0)
        step = -(-n // (workers * 3))                 # a few ranges per worker balances fast and slow cores
        ranges = [(r, min(n, r + step)) for r in range(0, n, step)]
        try:
            pool = ctx.Pool(workers, initializer=_init_worker, initargs=(counter,))
        except Exception:
            pool = None
        if pool is not None:
            try:
                res = [pool.apply_async(parse_range, (lay, a, b)) for a, b in ranges]
                seen, since = -1, time.monotonic()
                while not all(r.ready() for r in res):
                    if cancelled and cancelled():
                        pool.terminate()
                        return None
                    done = counter.value
                    if progress:
                        progress(min(.99, done / n), done)
                    # a reader that died (killed, out of memory) never answers: its range would be waited for forever
                    if done != seen:
                        seen, since = done, time.monotonic()
                    elif time.monotonic() - since > STALL_SECS:
                        raise NotAvailable("the file table readers stopped making progress")
                    time.sleep(.03)          # (was .1: the last range's answer waited up to that long for nothing)
                parts = [r.get() for r in res]
                pool.close()
            except NotAvailable:                      # the volume itself said no: reading it again would too
                pool.terminate()
                raise
            except Exception:
                pool.terminate()
                parts = []
    if not parts:                                     # single process (small MFT, or the pool could not start)
        parts = [parse_range(lay, 0, n)]
    if progress:
        progress(1.0, n)
    out = _join(parts, n)
    out.update(cluster=lay["cluster"], record=lay["rec"], mft_pieces=lay.get("pieces", 1))
    return out


def _join(parts, n):
    """The ranges parse_range returned, merged into whole-volume arrays (see read)."""
    flags = bytearray(n)
    parent = array("q", bytes(8 * n))
    size = array("q", bytes(8 * n))
    alloc = array("q", bytes(8 * n))
    mtime = array("I", bytes(4 * n))
    ext = array("H", bytes(2 * n))
    names, gix, exts = {}, {"": 0}, [""]
    foreign_all = []
    for r0, r1, pf, pp, ps, pa, pm, pe, pexts, pnames, pfor in parts:
        flags[r0:r1] = pf
        parent[r0:r1] = array("q", pp)
        size[r0:r1] = array("q", ps)
        alloc[r0:r1] = array("q", pa)
        mtime[r0:r1] = array("I", pm)
        remap = []
        for e in pexts:
            ix = gix.get(e)
            if ix is None:
                ix = len(exts)
                if ix < 65535:
                    gix[e] = ix
                    exts.append(e)
                else:
                    ix = 0
            remap.append(ix)
        if remap == list(range(len(remap))):        # this range found its extensions in the same order as the merge
            ext[r0:r1] = array("H", pe)
        else:
            ext[r0:r1] = array("H", map(remap.__getitem__, array("H", pe)))
        names.update(pnames)
        foreign_all.append(pfor)
    for pfor in foreign_all:                          # extension records whose base record was in another range
        for tgt, (xf, pnt, sz, al, mt, name) in pfor.items():
            if tgt >= n:
                continue
            if name is not None and not flags[tgt] & F_NAMED:    # the base record had no name of its own
                parent[tgt] = pnt
                names[tgt] = name
                dot = name.rfind(".")
                e = name[dot + 1:].lower() if dot > 0 else ""
                ix = gix.get(e)
                if ix is None and len(exts) < 65535:
                    ix = gix[e] = len(exts)
                    exts.append(e)
                ext[tgt] = ix or 0
                xf |= F_NAMED
            flags[tgt] |= xf
            if sz >= 0:
                size[tgt] = sz
            alloc[tgt] += al
            if mt:
                mtime[tgt] = mt
    return {"n": n, "flags": flags, "parent": parent, "size": size, "alloc": alloc, "mtime": mtime, "ext": ext,
            "names": names, "exts": exts}


def is_link(f):
    """True for junctions, mount points and symbolic links (flags value of one record)."""
    return f & F_REPARSE and not f & F_NOTLINK
