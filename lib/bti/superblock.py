# SPDX-License-Identifier: GPL-2.0-only
"""A bcachefs superblock's few fields the corpus changes, in every copy the layout lists, with the
checksum made again: hostile and unclean variants of a corpus image (docs/hardening.md).

Offsets are struct bch_sb's at upstream 11c35f7 (fs/format.rs); fuzz/fuzz_targets/common.rs repeats
the four it needs. Only crc32c_nonzero (the default) is recomputed; any other type is refused, not
guessed.

From winbcachefs bd3971c scripts/corpus/superblock.py, unchanged; the paths above are winbcachefs's.
"""

import struct

SB_OFFSET = 4096  # the first copy's, in bytes
SB_VERSION = 16  # version, version_min: u16 each; the checksum before them covers all from here on
SB_U64S = 124  # u32, the length of the fields
SB_FLAGS0 = 144  # clean: bit 1, csum_type: bits 2-7
SB_FLAGS5 = 184  # version_incompat: bits 32-47, version_incompat_allowed: bits 48-63
SB_FEATURES = 208  # u64[2]
SB_LAYOUT = 240
LAYOUT_NR = 18  # u8, how many copies
LAYOUT_OFFSETS = 24  # u64[], in sectors
SB_FIELDS = 752  # each field starts with its u64s and type, u32 each
SB_FIELD_CRYPT = 2
CRYPT_KDF_FLAGS = 16  # scrypt's N, r and p as 16-bit powers of two
CSUM_CRC32C_NONZERO = 1


def _table():
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x82F63B78 if c & 1 else c >> 1
        t.append(c)
    return t


_T = _table()


def crc32c(data, crc=0):
    """Castagnoli CRC, finished: crc32c(b"123456789") == 0xe3069283."""
    crc ^= 0xFFFFFFFF
    for b in data:
        crc = _T[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def offsets(d):
    lay = SB_OFFSET + SB_LAYOUT
    nr = d[lay + LAYOUT_NR]
    if not 1 <= nr <= 61:
        raise ValueError("superblock layout lists %d copies" % nr)
    return [struct.unpack_from("<Q", d, lay + LAYOUT_OFFSETS + 8 * i)[0] * 512 for i in range(nr)]


def csum_type(d, o):
    return (struct.unpack_from("<Q", d, o + SB_FLAGS0)[0] >> 2) & 0x3F


def length(d, o):
    """Bytes of the superblock at @o, its fields included."""
    return SB_FIELDS + struct.unpack_from("<I", d, o + SB_U64S)[0] * 8


def checksum(d, o):
    return crc32c(d[o + SB_VERSION:o + length(d, o)])


def fields(path):
    """version, version_min, clean, features[0], features[1] of the first copy."""
    with open(path, "rb") as f:
        d = f.read(SB_OFFSET + 4096)
    o = SB_OFFSET
    ver, vmin = struct.unpack_from("<HH", d, o + SB_VERSION)
    flags0 = struct.unpack_from("<Q", d, o + SB_FLAGS0)[0]
    lo, hi = struct.unpack_from("<QQ", d, o + SB_FEATURES)
    return {"version": ver, "version_min": vmin, "clean": (flags0 >> 1) & 1, "features": lo, "features_hi": hi}


def patch(path, change):
    """@change(data, offset) applied to every superblock copy of @path, each checksum made again."""
    with open(path, "r+b") as f:
        d = bytearray(f.read())
        for o in offsets(d):
            if csum_type(d, o) != CSUM_CRC32C_NONZERO or struct.unpack_from("<I", d, o)[0] != checksum(d, o):
                raise ValueError("%s: superblock at %d is not a crc32c one this can rewrite" % (path, o))
            change(d, o)
            d[o:o + SB_VERSION] = struct.pack("<I", checksum(d, o)) + bytes(SB_VERSION - 4)
        f.seek(0)
        f.write(d)


def set_version(path, major, minor):
    v = (major << 10) | minor
    patch(path, lambda d, o: struct.pack_into("<HH", d, o + SB_VERSION, v, v))


def set_version_incompat(path, major, minor):
    """Version, incompatible version and the incompatible version allowed all @major.@minor: a
    filesystem that has used a feature of that version."""
    v = (major << 10) | minor

    def change(d, o):
        struct.pack_into("<HH", d, o + SB_VERSION, v, v)
        f5 = struct.unpack_from("<Q", d, o + SB_FLAGS5)[0] & 0xFFFFFFFF
        struct.pack_into("<Q", d, o + SB_FLAGS5, f5 | v << 32 | v << 48)
    patch(path, change)


def clear_clean(path):
    def change(d, o):
        struct.pack_into("<Q", d, o + SB_FLAGS0, struct.unpack_from("<Q", d, o + SB_FLAGS0)[0] & ~2)
    patch(path, change)


def set_feature(path, bit):
    """Incompatible feature @bit (0-127) set: features[0] or features[1]."""
    def change(d, o):
        off = o + SB_FEATURES + 8 * (bit // 64)
        struct.pack_into("<Q", d, off, struct.unpack_from("<Q", d, off)[0] | 1 << (bit % 64))
    patch(path, change)


def set_scrypt_n(path, log2):
    """scrypt's N for the passphrase's key: 2^@log2."""
    def change(d, o):
        at, end = o + SB_FIELDS, o + length(d, o)
        while at < end:
            u64s, kind = struct.unpack_from("<II", d, at)
            if kind == SB_FIELD_CRYPT:
                struct.pack_into("<H", d, at + CRYPT_KDF_FLAGS, log2)
                return
            if not u64s:
                break
            at += u64s * 8
        raise ValueError("%s: no crypt field in the superblock at %d" % (path, o))
    patch(path, change)
