"""The raw MFT reader (engine/ntfs.py) against damaged and hostile volumes: every offset, length and size it reads
comes from the disk, so a broken record or boot sector must never crash it, hang it, make it read outside the
volume or allocate without bound, nor produce a size that can't be true. Also the space on disk of sparse and
compressed files.

Nothing here opens a real volume: ntfs._open is replaced by an in-memory image (the builders of test_ntfs_mft)."""
import multiprocessing
import random
import struct
import time
import unittest
from unittest import mock

from stellarhub.engine import ntfs
from tests.test_ntfs_mft import (CL, CLAIMED, GB, REC, SECTOR, SEQ_MFT, alist_entry, build, file_name, layout_of, mft_data,
                                 nonresident, pad8, read_of, record, resident, runlist, std_info)


def nonresident_on_disk(t, alloc, real, disk, runs, flags=0x8000, name=""):
    """A first $DATA piece with attribute flags (sparse 0x8000, compressed 0x0001) and the compressed size at 0x40
    (what really sits on the disk), as NTFS writes it for sparse and compressed streams."""
    nm = name.encode("utf-16-le")
    roff = len(pad8(bytes(0x48 + len(nm))))
    h = bytearray(roff)
    struct.pack_into("<IIBBHHH", h, 0, t, 0, 1, len(name), 0x48, flags, 0)
    struct.pack_into("<QQHH", h, 0x10, 0, sum(n for _, n in runs) - 1, roff, 0)
    struct.pack_into("<QQQQ", h, 0x28, alloc, real, real, disk)
    h[0x48:0x48 + len(nm)] = nm
    body = bytearray(pad8(bytes(h) + runlist(runs)))
    struct.pack_into("<I", body, 4, len(body))
    return bytes(body)


def volume_with(*files):
    """The reference volume with more records: (record number, [attributes]), each a file of the root folder."""
    def extra(v):
        for r, attrs in files:
            v.put(r, record(r, attrs))
    return build(extra=extra)


def reseal(b):
    """Applies the update sequence again (after a change), so the record passes its fixups."""
    usn = b[0x30:0x32]
    for i in range(1, REC // 512 + 1):
        e = i * 512 - 2
        b[0x30 + 2 * i:0x32 + 2 * i] = b[e:e + 2]
        b[e:e + 2] = usn


class OnDisk(unittest.TestCase):
    """The space a file really takes: a sparse or compressed stream takes its compressed size, and every stream
    counts (Windows' own file compression, as CompactOS uses it, keeps the data in a named stream,
    WofCompressedData, and leaves the unnamed one sparse and empty)."""

    def test_sparse_file(self):
        m = read_of(volume_with((30, [std_info(), file_name(5, "disk.vhdx"),
                                      nonresident_on_disk(0x80, 64 * GB, 60 * GB, 3 * CL, [(100, 3), (None, 10)])])))
        self.assertEqual((m["size"][30], m["alloc"][30]), (60 * GB, 3 * CL))

    def test_compressed_file_whose_data_is_in_a_named_stream(self):
        m = read_of(volume_with((30, [std_info(), file_name(5, "notepad.exe"),
                                      nonresident_on_disk(0x80, 400 * 1024, 360 * 1024, 0, [(None, 100)]),
                                      nonresident_on_disk(0x80, 4 * CL, 4 * CL, 4 * CL, [(110, 4)], flags=0,
                                                          name="WofCompressedData")])))
        self.assertEqual((m["size"][30], m["alloc"][30]), (360 * 1024, 4 * CL))


class DamagedRecords(unittest.TestCase):
    """A damaged record is read only inside itself, an impossible size is ignored and the scan goes on."""

    def damaged(self, attrs):
        return read_of(volume_with((30, [std_info(), file_name(5, "ok.bin"), resident(0x80, b"y" * 10)]),
                                   (31, attrs)))

    def test_name_pointing_outside_its_attribute(self):
        fn = bytearray(file_name(5, "a.txt"))
        struct.pack_into("<H", fn, 0x14, 0x300)            # the value's offset far past the attribute
        m = self.damaged([std_info(), bytes(fn), resident(0x80, b"z" * 5)])
        self.assertFalse(m["flags"][31] & ntfs.F_NAMED)
        self.assertEqual(m["size"][31], 5)
        self.assertEqual(m["size"][30], 10)                # the record before it is untouched

    def test_name_longer_than_its_attribute(self):
        fn = bytearray(file_name(5, "a.txt"))
        fn[0x18 + 0x40] = 200                              # 200 characters in a value that holds 5
        m = self.damaged([bytes(fn)])
        self.assertFalse(m["flags"][31] & ntfs.F_NAMED)

    def test_empty_name(self):
        m = self.damaged([std_info(), file_name(5, "")])
        self.assertFalse(m["flags"][31] & ntfs.F_NAMED)

    def test_impossible_sizes_are_ignored(self):
        """Sizes past what the arrays hold (they raised OverflowError and stopped the whole scan), a real size bigger
        than the allocated one, and space on disk bigger than the volume."""
        for real, alloc in (((1 << 64) - 1, (1 << 64) - 1), (20 * GB, 10 * GB), (GB, CLAIMED * CL + CL)):
            with self.subTest(real=real, alloc=alloc):
                m = self.damaged([std_info(), file_name(5, "big.bin"),
                                  nonresident(0x80, 0, 9, [(100, 10)], alloc, real)])
                self.assertTrue(m["flags"][31] & ntfs.F_NAMED)
                self.assertEqual((m["size"][31], m["alloc"][31]), (0, 0))

    def test_attribute_headers_too_short(self):
        d = bytearray(nonresident(0x80, 0, 9, [(100, 10)], 10 * CL, 10 * CL))
        struct.pack_into("<I", d, 4, 0x20)                 # a non-resident header cut at 0x20 bytes
        d = bytes(d[:0x20])
        si = bytearray(std_info())
        struct.pack_into("<I", si, 0x10, 8)                # $STANDARD_INFORMATION with an 8-byte value
        m = self.damaged([bytes(si), file_name(5, "short.bin"), d])
        self.assertEqual((m["size"][31], m["mtime"][31]), (0, 0))
        self.assertTrue(m["flags"][31] & ntfs.F_NAMED)
        self.assertEqual(m["size"][30], 10)


class DamagedLayout(unittest.TestCase):
    def test_boot_sector_sizes(self):
        """A cluster of 2**127 bytes (sectors per cluster 0x81) was allocated as one buffer; now refused, like the
        other sizes no NTFS volume has."""
        for off, val in ((0x0D, 0x81), (0x0D, 0), (0x0D, 0xF0), (0x0B, 300), (0x0B, 0)):
            with self.subTest(off=off, val=val):
                v = build()
                if off == 0x0B:
                    struct.pack_into("<H", v.img, off, val)
                else:
                    v.img[off] = val
                with self.assertRaises(ntfs.NotAvailable):
                    layout_of(v)

    def test_piece_outside_the_volume_is_refused_before_reading_through_it(self):
        """Record 6's piece maps VCN 4-7: before the volume, far past its end or sparse. It is refused when it is
        found, not followed to a negative offset (ValueError) or past the end to look for record 17."""
        for runs in ([(-40, 2), (40, 2)], [(CLAIMED + 5, 2), (40, 2)], [(None, 2), (40, 2)]):
            with self.subTest(runs=runs):
                def bad(v, runs=runs):
                    v.put(6, record(6, [mft_data(4, 7, runs)], base=SEQ_MFT << 48))
                with self.assertRaises(ntfs.NotAvailable):
                    layout_of(build(extra=bad))

    def test_attribute_list_reads_only_its_own_clusters(self):
        """A non-resident attribute list whose run says 100 clusters: only the cluster that holds it is read (a run
        of a whole volume was read into memory in one piece)."""
        v = build()
        entries = (alist_entry(0x10, 0, 0) + alist_entry(0x30, 0, 0) + alist_entry(0x80, 0, 0)
                   + alist_entry(0x80, 2, 17) + alist_entry(0x80, 4, 6) + alist_entry(0xB0, 0, 0))
        v.img[50 * CL:50 * CL + len(entries)] = entries
        al = nonresident(0x20, 0, 69, [(50, 70)], 70 * CL, len(entries))
        v.put(0, record(0, [std_info(), al, file_name(5, "$MFT", 3), mft_data(0, 1, [(10, 2)], 8)], seq=SEQ_MFT))
        reads = []

        def opener(volume):
            f = v.open(volume)
            real = f.readinto

            def readinto(b):
                reads.append(len(b))
                return real(b)
            f.readinto = readinto
            return f
        with mock.patch.object(ntfs, "_open", opener):
            lay = ntfs.layout("Z:")
        self.assertEqual(lay["runs"], [(10, 2), (20, 2), (30, 2), (40, 2)])
        self.assertLessEqual(max(reads), 4096)

    def test_too_many_pieces_or_passes(self):
        with mock.patch.object(ntfs, "MAX_PIECES", 2), self.assertRaises(ntfs.NotAvailable):
            layout_of(build())
        with mock.patch.object(ntfs, "MAX_PASSES", 1), self.assertRaises(ntfs.NotAvailable) as c:
            layout_of(build())                             # the reference volume needs two passes
        self.assertIn("steps", str(c.exception))

    def test_mutated_volumes_never_crash(self):
        """Random damage to the boot sector and to records (sealed again so their fixups pass): read() either works
        or raises NotAvailable, quickly, and every size it gives is possible on this volume. Quickly is counted in this
        thread's CPU time per read (~0.1 s at most here): what the reader itself does, which a PC busy with other work
        does not stretch (the whole loop took 31-57 s of wall clock on a loaded 2-core PC, 15 s of CPU)."""
        rnd = random.Random(20261128)
        worst = 0.0
        ok = refused = 0
        for _ in range(300):
            v = build()
            for _ in range(rnd.randint(1, 6)):
                r = 0 if rnd.random() < .15 else rnd.randrange(32)
                p = v.where(r)
                b = bytearray(v.img[p:p + REC])
                if not ntfs._fixup(b, 0, REC):
                    continue
                q = rnd.randrange(0x14, REC - 8)
                if rnd.random() < .5:
                    b[q] = rnd.randrange(256)
                else:
                    b[q:q + 8] = rnd.randbytes(8)
                reseal(b)
                v.img[p:p + REC] = b
            if rnd.random() < .2:
                v.img[rnd.randrange(0, 0x50)] = rnd.randrange(256)
            c0 = time.thread_time()
            try:
                m = read_of(v)
            except ntfs.NotAvailable:
                refused += 1
                continue
            finally:
                worst = max(worst, time.thread_time() - c0)
            ok += 1
            vol = CLAIMED * CL
            self.assertTrue(all(0 <= x <= ntfs.MAX_SIZE for x in m["size"]))
            self.assertTrue(all(0 <= x <= 8 * vol for x in m["alloc"]))   # a few streams, each inside the volume
        self.assertGreater(ok, 50)
        self.assertGreater(refused, 10)
        self.assertLess(worst, 2)                          # no damaged volume makes it loop


class StalledReaders(unittest.TestCase):
    def test_a_reader_that_never_answers(self):
        """A worker process that died leaves its range unanswered: read() gives up (NotAvailable) instead of waiting
        for it forever, and does not parse the whole MFT again in this process."""
        class Never:
            def ready(self):
                return False

        class Pool:
            terminated = False

            def apply_async(self, fn, args):
                return Never()

            def terminate(self):
                Pool.terminated = True

        class Value:
            value = 0

        class Ctx:
            def Value(self, *a):
                return Value()

            def Pool(self, *a, **k):
                return Pool()
        lay = {"n": 300_000, "rec": REC, "cluster": CL, "runs": [], "sector": SECTOR, "volume": "Z:"}
        with mock.patch.object(ntfs, "layout", return_value=lay), mock.patch.object(ntfs, "STALL_SECS", 0.3), \
                mock.patch.object(multiprocessing, "get_context", return_value=Ctx()), \
                mock.patch.object(ntfs, "parse_range", side_effect=AssertionError("parsed again")):
            with self.assertRaises(ntfs.NotAvailable):
                ntfs.read("Z:", workers=2)
        self.assertTrue(Pool.terminated)


if __name__ == "__main__":
    unittest.main()
