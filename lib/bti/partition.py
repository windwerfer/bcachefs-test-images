# SPDX-License-Identifier: GPL-2.0-only
"""Disk images with a partition table, as image files (docs/format.md, "partitions.json").

A GPT (protective MBR, header, entries and their backup) or a classic MBR of two primary partitions, both
aligned to 1 MiB, 512-byte sectors. Partition 1 is a stub: one boot sector with the signature of NTFS (GPT)
or exFAT (MBR) and zeros, no filesystem. Partition 2 is a given bcachefs image, byte for byte. Every ID is
fixed, so the same bcachefs image gives the same disk image.
"""

import hashlib
import json
import os
import struct
import uuid
import zlib

SECTOR = 512
ALIGN = 1 << 20
STUB_SIZE = 8 << 20
CHUNK = 1 << 20

# GPT (UEFI 2.10, 5.3)
ENTRIES, ENTRY_SIZE = 128, 128
ENTRIES_SECTORS = ENTRIES * ENTRY_SIZE // SECTOR
HEADER_SIZE = 92
BASIC_DATA = uuid.UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7")  # Microsoft basic data: NTFS, exFAT, FAT
LINUX_DATA = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4")  # Linux filesystem data
DISK_GUID = uuid.UUID("b71c0000-7e57-4000-8000-000000000000")
PART_GUIDS = [uuid.UUID("b71c0000-7e57-4000-8000-%012d" % i) for i in (1, 2)]
NAMES = ("stub", "bcachefs")

# MBR
MBR_SIGNATURE = 0xB71C7E57
MBR_NTFS_EXFAT, MBR_LINUX, MBR_PROTECTIVE = 0x07, 0x83, 0xEE
CHS_MAX = b"\xfe\xff\xff"  # past what CHS can address: use the LBA


def up(n, to=ALIGN):
    return (n + to - 1) // to * to


def ntfs_stub(first, sectors):
    """An NTFS boot sector's fixed fields: enough to be recognized, no filesystem behind it."""
    b = bytearray(SECTOR)
    b[0:11] = b"\xeb\x52\x90NTFS    "
    struct.pack_into("<HB", b, 11, SECTOR, 8)  # bytes per sector, sectors per cluster
    b[21] = 0xF8  # media: a fixed disk
    struct.pack_into("<HHI", b, 24, 63, 255, first)  # geometry, hidden sectors
    struct.pack_into("<IQQQ", b, 36, 0x00800080, sectors - 1, 4, 5)  # sectors, clusters of $MFT and $MFTMirr
    b[510:512] = b"\x55\xaa"
    return bytes(b)


def exfat_stub(first, sectors):
    """An exFAT boot sector's fixed fields: enough to be recognized, no filesystem behind it."""
    b = bytearray(SECTOR)
    b[0:11] = b"\xeb\x76\x90EXFAT   "
    struct.pack_into("<QQ", b, 64, first, sectors)
    # FAT offset and length, cluster heap offset, clusters, the root's cluster (sectors; clusters of 8)
    struct.pack_into("<IIIII", b, 80, 128, 128, 256, (sectors - 256) // 8, 2)
    struct.pack_into("<IHH", b, 100, MBR_SIGNATURE, 0x0100, 0)  # serial number, revision 1.0, flags
    b[108:112] = bytes((9, 3, 1, 0x80))  # sector and cluster shifts, FATs, drive
    b[510:512] = b"\x55\xaa"
    return bytes(b)


def mbr(parts, signature):
    """Sector 0 with the primary partitions @parts, (type, first sector, sectors) each, none bootable."""
    b = bytearray(SECTOR)
    struct.pack_into("<I", b, 440, signature)
    for i, (kind, first, sectors) in enumerate(parts):
        start = b"\x00\x02\x00" if first == 1 else CHS_MAX
        struct.pack_into("<B3sB3sII", b, 446 + 16 * i, 0, start, kind, CHS_MAX, first, sectors)
    b[510:512] = b"\x55\xaa"
    return bytes(b)


def gpt_entries(parts):
    """The partition entry array of @parts, (type GUID, partition GUID, first, sectors, name) each."""
    b = bytearray(ENTRIES * ENTRY_SIZE)
    for i, (kind, guid, first, sectors, name) in enumerate(parts):
        struct.pack_into("<16s16sQQQ72s", b, i * ENTRY_SIZE, kind.bytes_le, guid.bytes_le, first,
                         first + sectors - 1, 0, name.encode("utf-16-le"))
    return bytes(b)


def gpt_header(entries, total, backup):
    """The header sector for the entry array @entries of a disk of @total sectors: primary, or @backup."""
    mine, other = (total - 1, 1) if backup else (1, total - 1)
    table = total - 1 - ENTRIES_SECTORS if backup else 2
    h = bytearray(struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x00010000, HEADER_SIZE, 0, 0, mine, other,
                              2 + ENTRIES_SECTORS, total - 2 - ENTRIES_SECTORS, DISK_GUID.bytes_le, table,
                              ENTRIES, ENTRY_SIZE, zlib.crc32(entries)))
    struct.pack_into("<I", h, 16, zlib.crc32(h))
    return bytes(h) + bytes(SECTOR - HEADER_SIZE)


def tables(table, total, parts):
    """{byte offset: bytes} of partition table @table ("gpt" or "mbr") over a disk of @total sectors with two
    partitions at @parts, (first sector, sectors) each."""
    if table == "mbr":
        return {0: mbr([(k,) + p for k, p in zip((MBR_NTFS_EXFAT, MBR_LINUX), parts)], MBR_SIGNATURE)}
    entries = gpt_entries([(k, g) + p + (n,) for k, g, p, n in zip((BASIC_DATA, LINUX_DATA), PART_GUIDS, parts,
                                                                    NAMES)])
    return {0: mbr([(MBR_PROTECTIVE, 1, min(total - 1, 0xFFFFFFFF))], 0),
            SECTOR: gpt_header(entries, total, False), 2 * SECTOR: entries,
            (total - 1 - ENTRIES_SECTORS) * SECTOR: entries, (total - 1) * SECTOR: gpt_header(entries, total, True)}


def region_sha(path, offset, size):
    """sha256 of the @size bytes at @offset of @path."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(offset)
        while size:
            data = f.read(min(CHUNK, size))
            if not data:
                raise ValueError("%s ends inside a partition" % path)
            h.update(data)
            size -= len(data)
    return h.hexdigest()


def make(img, table, bcachefs_img, row):
    """The disk image file @img: @table, a stub, and a copy of @bcachefs_img, the image of row @row. Returns
    its partitions.json as a dict, read back from the file where it says what a partition holds."""
    size = os.path.getsize(bcachefs_img)
    if not size or size % SECTOR:
        raise ValueError("%s: %d bytes, not whole sectors" % (bcachefs_img, size))
    second = ALIGN + STUB_SIZE
    total = up(second + size) + ALIGN  # the last MiB: room for the backup GPT, and past the end in an MBR
    parts = [(ALIGN // SECTOR, STUB_SIZE // SECTOR), (second // SECTOR, size // SECTOR)]
    stub = {"gpt": ntfs_stub, "mbr": exfat_stub}[table](*parts[0])
    if os.path.exists(img):
        os.remove(img)
    with open(img, "wb") as out, open(bcachefs_img, "rb") as src:
        out.truncate(total)
        for offset, data in tables(table, total // SECTOR, parts).items():
            out.seek(offset)
            out.write(data)
        out.seek(ALIGN)
        out.write(stub)
        out.seek(second)
        for data in iter(lambda: src.read(CHUNK), b""):
            if data.count(0) == len(data):  # stays a hole
                out.seek(len(data), os.SEEK_CUR)
            else:
                out.write(data)
    gpt = table == "gpt"
    kinds = [str(BASIC_DATA), str(LINUX_DATA)] if gpt else ["0x%02x" % k for k in (MBR_NTFS_EXFAT, MBR_LINUX)]
    holds = ({"filesystem": "ntfs" if gpt else "exfat", "stub": True, "row": None},
             {"filesystem": "bcachefs", "stub": False, "row": row})
    return {"schema": 1, "table": table, "image": os.path.basename(img), "bytes": total, "sector_size": SECTOR,
            "disk_id": str(DISK_GUID) if gpt else "0x%08x" % MBR_SIGNATURE,
            "partitions": [dict(what, index=i + 1, type=kinds[i], id=str(PART_GUIDS[i]) if gpt else None,
                                name=NAMES[i] if gpt else None, first_sector=first, sectors=sectors,
                                offset=first * SECTOR, bytes=sectors * SECTOR,
                                sha256=region_sha(img, first * SECTOR, sectors * SECTOR))
                           for i, ((first, sectors), what) in enumerate(zip(parts, holds))]}


def text(d):
    """partitions.json's text for make()'s @d: sorted keys, as index.json."""
    return json.dumps(d, indent=1, sort_keys=True) + "\n"
