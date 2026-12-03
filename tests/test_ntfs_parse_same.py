"""The MFT parser was sped up (several header fields per struct call, the update sequence written out inline, the next
piece of the table read while this one is parsed): on every volume it must return exactly what the parser it
replaced returned, kept here as the reference. Built and damaged volumes from the NTFS tests, 4 KB records (the other
update sequence path), ranges split anywhere, one record per read, and a read error in the helper thread.

Nothing here opens a real volume: ntfs._open is replaced by an in-memory image."""
import io
import random
import struct
import threading
import unittest
from array import array
from unittest import mock

from stellarhub.engine import ntfs
from stellarhub.engine.ntfs import (ATTR_HDR, EPOCH, F_CLOUD, F_DIR, F_NAMED, F_NOTLINK, F_REPARSE, F_USED, FA_CLOUD,
                                    FA_REPARSE, KEEP_NAME_BYTES, LINK_TAGS, MAX_SIZE, REF_MASK, U16, U32, U64, _KEEP,
                                    _fixup, _segments)
from tests.test_ntfs_hardening import reseal, volume_with
from tests.test_ntfs_mft import REC, build, file_name, nonresident, resident, std_info


def reference_parse_range(lay, r0, r1, chunk_mb=8):
    """ntfs.parse_range as it was before (3.1.0), line for line."""
    m = r1 - r0
    rec, sector = lay["rec"], lay["sector"]
    flags = bytearray(m)
    parent = array("q", bytes(8 * m))
    size = array("q", bytes(8 * m))
    alloc = array("q", bytes(8 * m))
    mtime = array("I", bytes(4 * m))
    ext = array("H", bytes(2 * m))
    names, ext_ix, exts = {}, {"": 0}, [""]
    foreign = {}
    vol = lay.get("bytes") or MAX_SIZE
    chunk = max(rec, chunk_mb * 1024 * 1024 // rec * rec)
    buf = bytearray(chunk)
    mv = memoryview(buf)
    sig = b"FILE"
    with ntfs._open(lay["volume"]) as f:
        for pos, nbytes, first in _segments(lay, r0, r1):
            recno = first
            while nbytes > 0:
                want = min(chunk, nbytes)
                f.seek(pos)
                got = f.readinto(mv[:want])
                if not got:
                    break
                pos += got
                nbytes -= got
                for off in range(0, got - rec + 1, rec):
                    r = recno
                    recno += 1
                    if buf[off:off + 4] != sig:
                        continue
                    fl = U16(buf, off + 0x16)[0]
                    if not fl & 1 or not _fixup(buf, off, rec, sector):
                        continue
                    braw = U64(buf, off + 0x20)[0]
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
                    a = off + U16(buf, off + 0x14)[0]
                    end = off + rec
                    name = None
                    pref = pnt = 0
                    has_list = False
                    sz = -1
                    al = mt = fa = notlink = 0
                    while a + 0x18 <= end:
                        t, ln = ATTR_HDR(buf, a)
                        if t == 0xFFFFFFFF or ln < 0x18 or a + ln > end:
                            break
                        if t == 0x80:
                            if buf[a + 8]:
                                if ln >= 0x40 and U64(buf, a + 0x10)[0] == 0:
                                    dsz, dal = U64(buf, a + 0x30)[0], U64(buf, a + 0x28)[0]
                                    if U16(buf, a + 0x0C)[0] & 0x80FF:
                                        disk = U64(buf, a + 0x40)[0] if ln >= 0x48 else -1
                                    else:
                                        disk = dal
                                    if 0 <= disk <= vol and dsz <= dal <= MAX_SIZE and disk <= dal:
                                        al += disk
                                        if buf[a + 9] == 0:
                                            sz = dsz
                            elif buf[a + 9] == 0:
                                vo, vl = U16(buf, a + 0x14)[0], U32(buf, a + 0x10)[0]
                                if vo + vl <= ln:
                                    sz = vl
                        elif t == 0x30:
                            if not buf[a + 8]:
                                vo, vl = U16(buf, a + 0x14)[0], U32(buf, a + 0x10)[0]
                                c = a + vo
                                nl = buf[c + 0x40] if vo + 0x42 <= ln else 0
                                if nl and vo + vl <= ln and 0x42 + 2 * nl <= vl:
                                    ns = buf[c + 0x41]
                                    if name is None or (pref == 2 and ns != 2):
                                        name = buf[c + 0x42:c + 0x42 + 2 * nl].decode("utf-16-le", "replace")
                                        pref = ns
                                        pnt = U64(buf, c)[0] & REF_MASK
                        elif t == 0x10:
                            if not buf[a + 8]:
                                vo, vl = U16(buf, a + 0x14)[0], U32(buf, a + 0x10)[0]
                                if vl >= 0x24 and vo + vl <= ln:
                                    c = a + vo
                                    ft = U64(buf, c + 8)[0]
                                    if ft > EPOCH:
                                        mt = min(0xFFFFFFFF, (ft - EPOCH) // 10_000_000)
                                    fa = U32(buf, c + 0x20)[0]
                        elif t == 0x20:
                            has_list = True
                        elif t == 0xC0:
                            if not buf[a + 8]:
                                vo, vl = U16(buf, a + 0x14)[0], U32(buf, a + 0x10)[0]
                                if vl >= 4 and vo + vl <= ln and U32(buf, a + vo)[0] not in LINK_TAGS:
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
                        if fl & 2 or has_list or size[li] >= KEEP_NAME_BYTES or name[0] == "$" or name.lower() in _KEEP:
                            names[tgt] = name
    return (r0, r1, bytes(flags), parent.tobytes(), size.tobytes(), alloc.tobytes(), mtime.tobytes(), ext.tobytes(),
            exts, names, foreign)


def layout_and_opener(v):
    with mock.patch.object(ntfs, "_open", v.open):
        return ntfs.layout("Z:"), v.open


def record_4k(recno, attrs, flags=1, usn=0x0C0D, rec=4096):
    """A FILE record of `rec` bytes (4 KB: eight 512-byte strides in its update sequence). Its last attribute may
    fill it to the very end (no room left for the end marker): its last bytes are then in the last stride."""
    b = bytearray(rec)
    b[0:4] = b"FILE"
    n = rec // 512 + 1
    first = 0x48 if rec > 1024 else 0x38
    struct.pack_into("<HHQHHHH", b, 4, 0x30, n, 0, 1, 1, first, flags)
    a = first
    for x in attrs:
        b[a:a + len(x)] = x
        a += len(x)
    if a + 4 <= rec:
        struct.pack_into("<I", b, a, 0xFFFFFFFF)
    struct.pack_into("<IIQHHI", b, 0x18, min(rec, a + 8), rec, 0, 0, 0, recno)
    struct.pack_into("<H", b, 0x30, usn)
    for i in range(1, n):
        p = i * 512 - 2
        b[0x30 + 2 * i:0x32 + 2 * i] = b[p:p + 2]
        struct.pack_into("<H", b, p, usn)
    return b


class SameAsBefore(unittest.TestCase):
    def same(self, lay, opener, splits=None):
        n = lay["n"]
        cuts = splits or [(0, n), (0, n // 2), (n // 2, n), (3, n - 5), (7, 9)]
        with mock.patch.object(ntfs, "_open", opener):
            for r0, r1 in cuts:
                for chunk_mb in (8, 0):          # 0: one record per read, the helper thread on every record
                    self.assertEqual(ntfs.parse_range(lay, r0, r1, chunk_mb), reference_parse_range(lay, r0, r1, chunk_mb),
                                     (r0, r1, chunk_mb))

    def test_reference_volumes(self):
        self.same(*layout_and_opener(build()))
        self.same(*layout_and_opener(build(alist_resident=False)))
        big = nonresident(0x80, 0, 9, [(100, 10)], 3 * 1024 ** 2, 3 * 1024 ** 2)
        self.same(*layout_and_opener(volume_with(
            (12, [std_info(133_000_000_000_000_000, 0x20), file_name(5, "a.TXT"), resident(0x80, b"abc")]),
            (13, [std_info(0, 0x400), file_name(5, "link"), resident(0xC0, struct.pack("<I", 0xA0000003) + bytes(8))]),
            (14, [std_info(0, 0x400), file_name(5, "od"), resident(0xC0, struct.pack("<I", 0x9000001A) + bytes(8))]),
            (15, [std_info(0, 0x401000), file_name(5, "cloud.docx"), big]),
            (18, [std_info(), file_name(5, "PAGEFI~1.SYS", 2), file_name(5, "pagefile.sys", 1), resident(0x80, b"x")]),
            (19, [std_info(), file_name(5, "$Secure"), resident(0x80, b"")]),
            (20, [std_info(), file_name(5, "dumpstack.log.tmp"), resident(0x80, b"y" * 9)]),
            (21, [std_info(), file_name(5, "s" * 150 + ".bin"), resident(0x80, b"q")]),   # a name across byte 510
            # two pieces of $DATA in the base record: only the one starting at VCN 0 gives the sizes
            (22, [std_info(), file_name(5, "pieces.bin"), nonresident(0x80, 0, 0, [(100, 1)], 4096, 4000),
                  nonresident(0x80, 1, 3, [(110, 3)], 9 * 4096, 9 * 4096)]),
        )))

        def tail(v):    # a name that ends in the record's last two bytes (restored from the update sequence)
            v.put(23, record_4k(23, [std_info(), resident(0x80, bytes(552), name="pad"), file_name(5, "t" * 95 + ".bin")],
                                usn=0x0A0B, rec=REC))
        self.same(*layout_and_opener(build(extra=tail)))

    def test_damaged_volumes(self):
        rnd = random.Random(20261203)
        for _ in range(150):
            v = build()
            for _ in range(rnd.randint(1, 6)):
                r = rnd.randrange(32)
                p = v.where(r)
                b = bytearray(v.img[p:p + REC])
                if not ntfs._fixup(b, 0, REC):
                    continue
                roll = rnd.random()
                if roll < .15:                   # the update sequence itself: offset, count, check value
                    q = rnd.choice((4, 5, 6, 7, 0x30, 0x31, 510, 1022))
                    v.img[p + q] = rnd.randrange(256)
                    continue
                q = rnd.randrange(0x14, REC - 8)
                if roll < .6:
                    b[q] = rnd.randrange(256)
                else:
                    b[q:q + 8] = rnd.randbytes(8)
                reseal(b)
                v.img[p:p + REC] = b
            try:
                lay, opener = layout_and_opener(v)
            except ntfs.NotAvailable:
                continue
            self.same(lay, opener, [(0, lay["n"]), (5, 29)])

    def test_4k_records(self):
        rec, n = 4096, 12
        img = bytearray(4096 + rec * n)                 # cluster 0, then the MFT from cluster 1
        recs = {5: record_4k(5, [std_info(), file_name(5, ".")], flags=3),
                7: record_4k(7, [std_info(133_100_000_000_000_000, 0x20), file_name(5, "four.k"), resident(0x80, b"z" * 77)]),
                8: record_4k(8, [std_info(), file_name(5, "torn.bin"), resident(0x80, b"t")]),
                9: record_4k(9, [std_info(), file_name(5, "dir"), resident(0x90, bytes(40))], flags=3)}
        recs[8][5 * 512 - 2] ^= 0xFF                     # torn in its fifth stride
        for r, b in recs.items():
            img[4096 + r * rec:4096 + (r + 1) * rec] = b
        lay = {"volume": "Z:", "rec": rec, "sector": 512, "cluster": 4096, "runs": [(1, n)], "n": n, "bytes": 2 ** 40}
        opener = lambda volume: io.BytesIO(bytes(img))   # noqa: E731
        self.same(lay, opener, [(0, n), (6, 9)])
        with mock.patch.object(ntfs, "_open", opener):
            out = ntfs.parse_range(lay, 0, n)
        self.assertEqual(array("q", out[4])[7], 77)
        self.assertEqual(out[2][8], 0)                   # the torn record is left out

    def test_a_read_error_reaches_the_caller(self):
        lay, opener = layout_and_opener(build())

        class Failing(io.BytesIO):
            reads = 0

            def readinto(self, b):
                Failing.reads += 1
                if Failing.reads == 3:
                    raise OSError(23, "data error (cyclic redundancy check)")
                return super().readinto(b)
        img = bytes(build().img)
        before = {t for t in threading.enumerate()}
        with mock.patch.object(ntfs, "_open", lambda volume: Failing(img)), self.assertRaises(OSError):
            ntfs.parse_range(lay, 0, lay["n"], chunk_mb=0)
        self.assertFalse([t for t in threading.enumerate() if t not in before and t.name == "mft-read"])


if __name__ == "__main__":
    unittest.main()
