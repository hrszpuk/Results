"""Reading the 20-byte records Master wrote to the SD card.

Layout, from src/Master/storage.c:

    [0]      magic 0x5A
    [1]      kind: 1 frame, 2 ground mark, 3 boot
    [2]      flags: bit0 = sent by Master rather than received
    [3]      dlc
    [4..7]   milliseconds since boot, little-endian
    [8..9]   CAN id, little-endian
    [10..17] payload, zero padded
    [18..19] CRC-16/CCITT-FALSE over bytes 0..17

Records are found by magic plus a passing CRC, never by fixed offset. A power
cut mid-write leaves a torn record, and 0x5A occurs inside CAN payloads often
enough to matter, so only the CRC can say where a record really starts. The
cost of getting this wrong is not one bad row, it is every row after it.
"""
from collections import namedtuple

from . import config

Record = namedtuple("Record", "t_ms kind sent can_id dlc data")

_POLY = 0x1021
_TABLE = []
for _b in range(256):
    _c = _b << 8
    for _ in range(8):
        _c = ((_c << 1) ^ _POLY) & 0xFFFF if _c & 0x8000 else (_c << 1) & 0xFFFF
    _TABLE.append(_c)


def crc16(data, crc=0xFFFF):
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection."""
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


def _valid(rec):
    return (rec[0] == config.REC_MAGIC
            and crc16(rec[:18]) == (rec[18] | (rec[19] << 8)))


def _unpack(rec):
    return Record(
        t_ms=int.from_bytes(rec[4:8], "little"),
        kind=rec[1],
        sent=bool(rec[2] & config.FLAG_SENT),
        can_id=rec[8] | (rec[9] << 8),
        dlc=min(rec[3], 8),
        data=bytes(rec[10:18]),
    )


def read_file(path):
    """Every valid record in one file, plus how many bytes were skipped.

    Returns (records, torn_bytes). The fast path advances 20 at a time and
    only falls back to a byte-by-byte search when a record fails to validate,
    so a clean file costs one CRC per record.
    """
    blob = memoryview(open(path, "rb").read())
    n = len(blob)
    out, torn, off = [], 0, 0
    while off + config.REC_LEN <= n:
        rec = blob[off:off + config.REC_LEN]
        if _valid(rec):
            out.append(_unpack(rec))
            off += config.REC_LEN
        else:
            off += 1
            torn += 1
    return out, torn


def summarise(records):
    """Counts by kind, for a manifest row."""
    frames = sum(1 for r in records if r.kind == config.REC_KIND_FRAME)
    boots = sum(1 for r in records if r.kind == config.REC_KIND_BOOT)
    marks = sum(1 for r in records if r.kind == config.REC_KIND_MARK)
    return {"records": len(records), "frames": frames, "boots": boots, "marks": marks}
