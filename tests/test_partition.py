# SPDX-License-Identifier: GPL-2.0-only
"""partition.py: its disk images read by a parser written here from the UEFI specification and the classic MBR
layout. It shares nothing with the writer: no constant, no struct format, no function."""

import binascii
import os
import tempfile
import unittest

import support  # noqa: F401  (sys.path)
from bti import partition

MIB = 1 << 20


def le(b):
    return int.from_bytes(b, "little")


def guid(b):
    """The text of a GUID as GPT stores it: its first three groups are little-endian."""
    h = b[3::-1] + b[5:3:-1] + b[7:5:-1] + b[8:16]
    t = h.hex()
    return "-".join((t[:8], t[8:12], t[12:16], t[16:20], t[20:]))


def parse_mbr(disk):
    """[(boot flag, type, first sector, sectors)] of the entries of sector 0 that are used."""
    if disk[510:512] != b"\x55\xaa":
        raise ValueError("no MBR signature")
    entries = [disk[446 + 16 * i:462 + 16 * i] for i in range(4)]
    return [(e[0], e[4], le(e[8:12]), le(e[12:16])) for e in entries if e != bytes(16)]


def parse_gpt_header(disk, sector):
    """The header in @sector with its checks: signature, revision, its CRC, its own place, the entries' CRC."""
    h = disk[512 * sector:512 * (sector + 1)]
    size = le(h[12:16])
    if h[:8] != b"EFI PART" or h[8:12] != b"\x00\x00\x01\x00" or not 92 <= size <= 512:
        raise ValueError("sector %d: not a GPT header" % sector)
    if binascii.crc32(h[:16] + bytes(4) + h[20:size]) != le(h[16:20]):
        raise ValueError("sector %d: header CRC" % sector)
    if le(h[20:24]) or any(h[size:]) or le(h[24:32]) != sector:
        raise ValueError("sector %d: reserved bytes or MyLBA" % sector)
    count, entry = le(h[80:84]), le(h[84:88])
    at = 512 * le(h[72:80])
    table = disk[at:at + count * entry]
    if len(table) != count * entry or binascii.crc32(table) != le(h[88:92]):
        raise ValueError("sector %d: entries CRC" % sector)
    return {"other": le(h[32:40]), "first": le(h[40:48]), "last": le(h[48:56]), "disk": guid(h[56:72]),
            "table": (at // 512, (count * entry + 511) // 512), "count": count,
            "entries": [table[i * entry:(i + 1) * entry] for i in range(count)]}


def parse_gpt(disk):
    """(disk GUID, [(type, GUID, first sector, last sector, attributes, name)]) with primary and backup checked
    against each other and every range inside the usable one."""
    end = len(disk) // 512 - 1
    one, two = parse_gpt_header(disk, 1), parse_gpt_header(disk, end)
    if (one["other"], two["other"]) != (end, 1):
        raise ValueError("the headers do not name each other")
    for key in ("first", "last", "disk", "entries"):
        if one[key] != two[key]:
            raise ValueError("primary and backup differ in %s" % key)
    if one["table"][0] < 2 or sum(one["table"]) > one["first"]:
        raise ValueError("the primary entries lie outside their place")
    if two["table"][0] <= two["last"] or sum(two["table"]) > end:
        raise ValueError("the backup entries lie outside their place")
    parts = [(guid(e[:16]), guid(e[16:32]), le(e[32:40]), le(e[40:48]), le(e[48:56]),
              e[56:128].decode("utf-16-le").rstrip("\0")) for e in one["entries"] if any(e[:16])]
    at = one["first"]
    for p in sorted(parts, key=lambda p: p[2]):
        if not at <= p[2] <= p[3] <= one["last"]:
            raise ValueError("partition %s overlaps or lies outside" % p[1])
        at = p[3] + 1
    return one["disk"], parts


class Disk(unittest.TestCase):
    # whole MiB, and a size that leaves a gap after partition 2
    SIZES = (2 * MIB, 3 * MIB + 3 * 512)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def make(self, table, size=2 * MIB, name="disk.img"):
        """(the image's bytes, make()'s description, the bcachefs image's bytes)."""
        data = b"start" + bytes(size - 8) + b"end"
        src, img = os.path.join(self.dir, "fs.img"), os.path.join(self.dir, name)
        with open(src, "wb") as f:
            f.write(data)
        what = partition.make(img, table, src, "smoke")
        with open(img, "rb") as f:
            return f.read(), what, data

    def test_gpt(self):
        for size in self.SIZES:
            disk, what, data = self.make("gpt", size)
            self.assertEqual(len(disk) % MIB, 0)
            self.assertEqual(parse_mbr(disk), [(0, 0xEE, 1, len(disk) // 512 - 1)])  # protective
            disk_id, parts = parse_gpt(disk)
            self.assertEqual([p[0] for p in parts], ["ebd0a0a2-b9e5-4433-87c0-68b6b72699c7",   # basic data
                                                     "0fc63daf-8483-4772-8e79-3d69d8477de4"])  # Linux
            self.assertEqual([p[5] for p in parts], ["stub", "bcachefs"])
            self.assertEqual(len({disk_id} | {p[1] for p in parts}), 3)
            self.assertEqual(what["disk_id"], disk_id)
            self.described(what, disk, data, [(p[0], p[1], p[2], p[3] - p[2] + 1, p[5]) for p in parts])
            self.assertEqual(disk[MIB:MIB + 11], b"\xeb\x52\x90NTFS    ")

    def test_mbr(self):
        for size in self.SIZES:
            disk, what, data = self.make("mbr", size)
            parts = parse_mbr(disk)
            self.assertEqual([p[:2] for p in parts], [(0, 0x07), (0, 0x83)])
            self.assertLessEqual(parts[0][2] + parts[0][3], parts[1][2])
            self.assertEqual(what["disk_id"], "0x%08x" % le(disk[440:444]))
            self.described(what, disk, data, [("0x%02x" % t, None, first, n, None) for _, t, first, n in parts])
            self.assertEqual(disk[MIB:MIB + 11], b"\xeb\x76\x90EXFAT   ")
            self.assertEqual((le(disk[MIB + 64:MIB + 72]), le(disk[MIB + 72:MIB + 80])), parts[0][2:])
            with self.assertRaisesRegex(ValueError, "not a GPT header"):
                parse_gpt(disk)

    def described(self, what, disk, data, parts):
        """partitions.json says what the parser found, and what lies there."""
        self.assertEqual((what["schema"], what["image"], what["bytes"], what["sector_size"]),
                         (1, "disk.img", len(disk), 512))
        self.assertEqual([(p["index"], p["type"], p["id"], p["first_sector"], p["sectors"], p["name"])
                          for p in what["partitions"]],
                         [(i + 1, t, g, first, n, name) for i, (t, g, first, n, name) in enumerate(parts)])
        for p in what["partitions"]:
            self.assertEqual((p["offset"], p["bytes"]), (512 * p["first_sector"], 512 * p["sectors"]))
            self.assertEqual(p["offset"] % MIB, 0)
            self.assertLessEqual(p["offset"] + p["bytes"], len(disk))
            held = disk[p["offset"]:p["offset"] + p["bytes"]]
            self.assertEqual(p["sha256"], partition.hashlib.sha256(held).hexdigest())
        stub, fs = what["partitions"]
        self.assertEqual((stub["stub"], stub["row"], fs["stub"], fs["filesystem"], fs["row"]),
                         (True, None, False, "bcachefs", "smoke"))
        self.assertEqual(disk[fs["offset"]:fs["offset"] + fs["bytes"]], data)
        boot = disk[stub["offset"]:stub["offset"] + 512]
        self.assertEqual(boot[510:], b"\x55\xaa")
        self.assertFalse(any(disk[stub["offset"] + 512:stub["offset"] + stub["bytes"]]))  # one sector, no more

    def test_the_parser_sees_a_broken_table(self):
        disk, _, _ = self.make("gpt")
        end = len(disk) - 512
        for at, want in ((512 + 40, "header CRC"), (1024, "entries CRC"), (end + 56, "header CRC"),
                         (end - 512, "entries CRC"), (510, "no MBR")):
            bad = bytearray(disk)
            bad[at] ^= 1
            with self.assertRaisesRegex(ValueError, want):
                parse_mbr(bad)
                parse_gpt(bytes(bad))

    def test_the_same_image_every_time_and_nothing_left_of_an_old_file(self):
        for table in ("gpt", "mbr"):
            first = self.make(table)[0]
            with open(os.path.join(self.dir, "disk.img"), "wb") as f:
                f.write(b"\xff" * (20 * MIB))
            self.assertEqual(self.make(table)[0], first)

    def test_an_image_of_no_whole_sectors_is_refused(self):
        src = os.path.join(self.dir, "fs.img")
        for data in (b"", b"x" * 513):
            with open(src, "wb") as f:
                f.write(data)
            with self.assertRaisesRegex(ValueError, "not whole sectors"):
                partition.make(os.path.join(self.dir, "disk.img"), "gpt", src, "smoke")


if __name__ == "__main__":
    unittest.main()
