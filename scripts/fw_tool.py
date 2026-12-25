#!/usr/bin/env python3
"""Inspect / re-seal / string-patch a cuco.plug.v3 1.1.3 firmware image.

Layout observed in firmware 1.1.3 (file size 1,531,864 bytes):
  [0x0 .. 0x175f84)  ESP32-C3 app image (0xE9, 5 segments, entry 0x42000020)
  [0x175f84 .. 0x175f90) zero padding
  [0x175f90 .. 0x175fb0) SHA-256 of bytes [0 .. 0x175f90)   (ESP-IDF image digest)
  [0x175fb0 .. 0x175fd8) 40-byte RECOVERYTAG trailer:
        +0   24 bytes ASCII  "0x5245434f56455259544147"
        +24  8 bytes  01 00 02 00 00 00 00 00  (observed constant, left untouched)
        +32  u32 big-endian    total file length
        +36  u32 little-endian CRC32 (zlib variant, see recovery_crc)

After ANY byte change you must call `reseal` (recomputes SHA-256 + trailer length/CRC)
and then pass the new md5 to miIO.ota. Tested on real hardware: a string-patched image
resealed this way installed successfully with signed_file=False.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import zlib

TAG = b"0x5245434f56455259544147"


def recovery_crc(data: bytes | bytearray) -> int:
    """CRC32 used by the RECOVERYTAG trailer (reflected table, no final xor)."""
    return (zlib.crc32(data, 0xFFFFFFFF) ^ 0xFFFFFFFF) & 0xFFFFFFFF


def locate(data: bytes | bytearray) -> tuple[int, int]:
    """Return (sha_pos, tag_pos). Raises ValueError when the trailer is not where expected."""
    i = data.rfind(TAG)
    if i < 0 or i + 40 != len(data):
        raise ValueError("40-byte RECOVERYTAG trailer not found at end of file")
    sha_pos = i - 32
    if sha_pos <= 0:
        raise ValueError("bad trailer position")
    return sha_pos, i


def reseal(data: bytes | bytearray) -> bytearray:
    """Recompute ESP SHA-256 and RECOVERYTAG length/CRC after an in-place edit. Length stays the same."""
    d = bytearray(data)
    sha_pos, i = locate(d)
    d[sha_pos:i] = hashlib.sha256(bytes(d[:sha_pos])).digest()
    struct.pack_into(">I", d, i + 32, len(d))
    struct.pack_into("<I", d, i + 36, recovery_crc(bytes(d[:-4])))
    return d


def describe(data: bytes | bytearray) -> None:
    if len(data) < 64 or data[0] != 0xE9:
        print("not an ESP app image (magic != 0xE9); length", len(data))
        return
    segs = data[1]
    mode, size_speed = data[2], data[3]
    entry = struct.unpack_from("<I", data, 4)[0]
    print(f"size={len(data)} magic=0x{data[0]:02x} segments={segs} flash_mode={mode} size/speed=0x{size_speed:02x} entry=0x{entry:08x}")
    off = 24
    for k in range(segs):
        load, ln = struct.unpack_from("<II", data, off)
        off += 8
        print(f"  seg{k}: load=0x{load:08x} len=0x{ln:x} data=[0x{off:x}..0x{off+ln:x})")
        off += ln
    print(f"  end of segments: 0x{off:x}")
    try:
        sha_pos, i = locate(data)
    except ValueError as e:
        print("trailer:", e)
        return
    sha_ok = hashlib.sha256(bytes(data[:sha_pos])).digest() == bytes(data[sha_pos:i])
    stored_len = struct.unpack_from(">I", data, i + 32)[0]
    stored_crc = struct.unpack_from("<I", data, i + 36)[0]
    calc_crc = recovery_crc(bytes(data[:-4]))
    print(f"  sha256 at 0x{sha_pos:x}: {'OK' if sha_ok else 'MISMATCH'}")
    print(f"  RECOVERYTAG at 0x{i:x}: stored_len={stored_len} ({'OK' if stored_len == len(data) else 'MISMATCH'}) stored_crc=0x{stored_crc:08x} calc_crc=0x{calc_crc:08x} ({'OK' if stored_crc == calc_crc else 'MISMATCH'})")
    print("  md5:", hashlib.md5(data).hexdigest())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="print layout and verify both checksums")
    p.add_argument("file")

    p = sub.add_parser("reseal", help="recompute SHA-256 + trailer length/CRC, write out")
    p.add_argument("file")
    p.add_argument("-o", "--output", required=True)

    p = sub.add_parser("patch-string", help="replace one unique ASCII string in place, pad with spaces, then reseal")
    p.add_argument("file")
    p.add_argument("--old", required=True, help="exact unique ASCII text to replace")
    p.add_argument("--new", required=True, help="replacement, must not be longer than --old")
    p.add_argument("-o", "--output", required=True)

    args = ap.parse_args()
    data = open(args.file, "rb").read()

    if args.cmd == "info":
        describe(data)
        return 0

    if args.cmd == "reseal":
        d = reseal(data)
        with open(args.output, "wb") as f:
            f.write(d)
        describe(d)
        return 0

    if args.cmd == "patch-string":
        old = args.old.encode("ascii")
        new = args.new.encode("ascii")
        hit = data.find(old)
        if hit < 0 or data.count(old) != 1:
            sys.exit(f"--old must occur exactly once (found {data.count(old)})")
        if len(new) > len(old):
            sys.exit(f"replacement is longer than original ({len(new)} > {len(old)})")
        d = bytearray(data)
        d[hit:hit + len(old)] = new + b" " * (len(old) - len(new))
        out = reseal(d)
        with open(args.output, "wb") as f:
            f.write(out)
        print(f"patched ASCII at file offset 0x{hit:x}: {len(old)} bytes -> {len(new)} bytes + {len(old)-len(new)} spaces")
        print("changed bytes total:", sum(1 for a, b in zip(data, out) if a != b))
        describe(out)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
