"""Sims 4 save file (.save) parser.

A save is a DBPF v2.1 package. One resource of type 0x0000000D holds the whole
SaveGameData protobuf message (households, Sims, zones, ...); the other resources
are thumbnails and per-zone data. Resources are compressed with zlib or with the
game's internal RefPack compression.

References (local copies in dev/ref/sims4-modding):
  - TS4 Modders Reference: "Database Package File (DBPF) format" and
    "Internal Compression of DBPF Files" (Fogity)
  - Llama Logic LlamaLogic.Protobuf .proto files (MIT), compiled into sims4mcp.protos
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from sims4mcp.models import (
    Career,
    Household,
    HouseholdFunds,
    SaveFile,
    Sim,
    SimAge,
    SimGender,
)
from sims4mcp.protos import FileSerialization_pb2

DBPF_MAGIC = b"DBPF"
DBPF_HEADER_LEN = 96

# Resource types
TYPE_SAVE_GAME_DATA = 0x0000000D

# Compression types from the index entry
COMPRESS_NONE = 0x0000
COMPRESS_ZLIB = 0x5A42
COMPRESS_DELETED = 0xFFE0
COMPRESS_STREAMABLE = 0xFFFE
COMPRESS_INTERNAL = 0xFFFF

# Index header flags: the value is stored once in the index header, not per entry
INDEX_CONST_TYPE = 0x1
INDEX_CONST_GROUP = 0x2
INDEX_CONST_INSTANCE_HI = 0x4

# Game enums (Age and Gender are bit flags in the game's sim_info_types)
AGE_MAP = {
    1: SimAge.BABY,
    2: SimAge.TODDLER,
    4: SimAge.CHILD,
    8: SimAge.TEEN,
    16: SimAge.YOUNG_ADULT,
    32: SimAge.ADULT,
    64: SimAge.ELDER,
    128: SimAge.INFANT,
}
GENDER_MAP = {4096: SimGender.MALE, 8192: SimGender.FEMALE}


@dataclass
class IndexEntry:
    type_id: int
    group_id: int
    instance_id: int
    offset: int
    size: int
    compressed_size: int
    compression: int


def refpack_decompress(data: bytes) -> bytes:
    """Decompress the game's internal (RefPack/QFS) compression."""
    if len(data) < 5 or data[1] != 0xFB:
        raise ValueError("Not a RefPack stream")
    flags = data[0]
    size_len = 4 if flags & 0x80 else 3
    pos = 2
    size = int.from_bytes(data[pos : pos + size_len], "big")
    pos += size_len
    if flags & 0x01:  # a compressed-size field follows; not needed here
        pos += size_len
    out = bytearray()
    n = len(data)
    try:
        _refpack_loop(data, pos, n, size, out)
    except IndexError:
        raise ValueError("Truncated RefPack stream") from None
    if len(out) != size:
        raise ValueError(f"RefPack size mismatch: header {size}, got {len(out)}")
    return bytes(out)


def _refpack_loop(data: bytes, pos: int, n: int, size: int, out: bytearray) -> None:
    while pos < n:
        b0 = data[pos]
        if b0 < 0x80:
            b1 = data[pos + 1]
            pos += 2
            plain = b0 & 0x03
            copy = ((b0 & 0x1C) >> 2) + 3
            dist = ((b0 & 0x60) << 3) + b1 + 1
        elif b0 < 0xC0:
            b1, b2 = data[pos + 1], data[pos + 2]
            pos += 3
            plain = b1 >> 6
            copy = (b0 & 0x3F) + 4
            dist = ((b1 & 0x3F) << 8) + b2 + 1
        elif b0 < 0xE0:
            b1, b2, b3 = data[pos + 1], data[pos + 2], data[pos + 3]
            pos += 4
            plain = b0 & 0x03
            copy = ((b0 & 0x0C) << 6) + b3 + 5
            dist = ((b0 & 0x10) << 12) + (b1 << 8) + b2 + 1
        elif b0 < 0xFC:
            pos += 1
            plain = ((b0 & 0x1F) << 2) + 4
            copy = 0
            dist = 0
        else:  # end block: up to 3 trailing literal bytes
            pos += 1
            out += data[pos : pos + (b0 & 0x03)]
            break
        if pos + plain > n:
            raise IndexError
        out += data[pos : pos + plain]
        pos += plain
        if copy:
            start = len(out) - dist
            if start < 0:
                raise ValueError("RefPack back-reference before start of output")
            if dist >= copy:
                out += out[start : start + copy]
            else:  # overlapping copy repeats the last `dist` bytes
                for i in range(copy):
                    out.append(out[start + i])
        if len(out) > size:  # stop early instead of inflating past the declared size
            return


class DBPFReader:
    """Reads a DBPF v2 package (a .save or .package), decompressing resources on demand."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data = path.read_bytes()
        self._entries: list[IndexEntry] = []
        self._parse_header()

    def _parse_header(self) -> None:
        data = self._data
        if data[:4] != DBPF_MAGIC:
            raise ValueError(f"Not a DBPF file (magic: {data[:4]!r})")
        if len(data) < DBPF_HEADER_LEN:
            raise ValueError("Truncated DBPF header")
        major, minor = struct.unpack_from("<II", data, 4)
        if major != 2:
            raise ValueError(f"Unsupported DBPF version {major}.{minor}; need v2")
        index_count, index_short, index_size = struct.unpack_from("<III", data, 36)
        (index_long,) = struct.unpack_from("<Q", data, 64)
        index_offset = index_short or index_long
        if index_count == 0:
            return
        if index_offset + index_size > len(data):
            raise ValueError("DBPF index lies outside the file")
        try:
            self._parse_index(index_offset, index_count)
        except struct.error:
            raise ValueError("Truncated DBPF index") from None

    def _parse_index(self, off: int, count: int) -> None:
        data = self._data
        (flags,) = struct.unpack_from("<I", data, off)
        off += 4
        const: dict[int, int] = {}
        for bit in (INDEX_CONST_TYPE, INDEX_CONST_GROUP, INDEX_CONST_INSTANCE_HI):
            if flags & bit:
                (const[bit],) = struct.unpack_from("<I", data, off)
                off += 4
        for _ in range(count):
            fields = []
            for bit in (INDEX_CONST_TYPE, INDEX_CONST_GROUP, INDEX_CONST_INSTANCE_HI):
                if bit in const:
                    fields.append(const[bit])
                else:
                    fields.append(struct.unpack_from("<I", data, off)[0])
                    off += 4
            type_id, group_id, instance_hi = fields
            instance_lo, offset, csize_raw, size = struct.unpack_from("<IIII", data, off)
            off += 16
            compression = COMPRESS_NONE
            if csize_raw & 0x80000000:  # extended entry
                (compression,) = struct.unpack_from("<H", data, off)
                off += 4  # compression type + committed flag
            self._entries.append(
                IndexEntry(
                    type_id=type_id,
                    group_id=group_id,
                    instance_id=(instance_hi << 32) | instance_lo,
                    offset=offset,
                    size=size,
                    compressed_size=csize_raw & 0x7FFFFFFF,
                    compression=compression,
                )
            )

    def get_resource(self, type_id: int) -> bytes | None:
        """Find the first resource of *type_id*, decompress and return it."""
        for entry in self._entries:
            if entry.type_id == type_id:
                return self._decompress_entry(entry)
        return None

    def get_resources(self, type_id: int) -> list[bytes]:
        """Return all resources matching *type_id*."""
        return [self._decompress_entry(e) for e in self._entries if e.type_id == type_id]

    def _decompress_entry(self, entry: IndexEntry) -> bytes:
        end = entry.offset + entry.compressed_size
        if end > len(self._data):
            raise ValueError(f"Resource 0x{entry.type_id:08X} lies outside the file")
        raw = self._data[entry.offset : end]
        if entry.compression == COMPRESS_NONE:
            out = raw
        elif entry.compression == COMPRESS_ZLIB:
            out = zlib.decompressobj().decompress(raw, entry.size + 1)
        elif entry.compression == COMPRESS_INTERNAL:
            out = refpack_decompress(raw)
        else:
            raise ValueError(f"Unsupported compression 0x{entry.compression:04X}")
        if len(out) != entry.size:
            raise ValueError(
                f"Resource 0x{entry.type_id:08X}: expected {entry.size} bytes, got {len(out)}"
            )
        return out


class SaveFileParser:
    """Parses a Sims 4 save into structured Python objects."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._dbpf = DBPFReader(path)

    def read_save_game_data(self) -> FileSerialization_pb2.SaveGameData:
        """Return the raw SaveGameData protobuf message of the save."""
        blobs = self._dbpf.get_resources(TYPE_SAVE_GAME_DATA)
        if len(blobs) != 1:
            raise ValueError(f"Expected one SaveGameData resource, found {len(blobs)}")
        message = FileSerialization_pb2.SaveGameData()
        message.ParseFromString(blobs[0])
        return message

    def parse(self) -> SaveFile:
        if not self._dbpf._entries:
            return SaveFile(path=self.path, name=self.path.stem)
        sgd = self.read_save_game_data()
        households = {
            hh.household_id: Household(
                id=hh.household_id,
                name=hh.name or "Unnamed",
                funds=HouseholdFunds(simoleons=float(hh.money)),
                is_player=hh.is_player,
            )
            for hh in sgd.households
        }
        for sd in sgd.sims:
            sim = _sim_from_proto(sd)
            hh = households.get(sd.household_id)
            if hh is not None:
                hh.sims.append(sim)
        return SaveFile(
            path=self.path,
            name=self.path.stem,
            households=list(households.values()),
            slot_name=sgd.save_slot.slot_name,
            active_household_id=sgd.save_slot.active_household_id or None,
        )


def _sim_from_proto(sd: FileSerialization_pb2.SimData) -> Sim:
    attrs = sd.attributes
    # Trait and career ids are tuning instance ids; names need the game's tuning files.
    careers = attrs.sim_careers.careers
    career = (
        Career(
            name=f"0x{careers[0].career_uid:016X}",
            level=careers[0].user_display_level or careers[0].track_level + 1,
            track=f"0x{careers[0].track_uid:016X}" if careers[0].track_uid else None,
        )
        if careers
        else None
    )
    death_type = attrs.death_tracker.death_type
    return Sim(
        id=sd.sim_id,
        first_name=sd.first_name,
        last_name=sd.last_name,
        age=AGE_MAP.get(sd.age),
        gender=GENDER_MAP.get(sd.gender),
        traits=[f"0x{t:016X}" for t in attrs.trait_tracker.trait_ids],
        career=career,
        money=float(sd.money),
        household_id=sd.household_id or None,
        is_death=bool(death_type),
        death_type=str(death_type) if death_type else None,
    )


def find_saves(search_path: Path | None = None) -> list[Path]:
    """Locate Sims 4 save files, oldest first, so callers take the newest with [-1]."""
    default = Path.home() / "Documents" / "Electronic Arts" / "The Sims 4" / "saves"
    root = search_path or default
    if not root.is_dir():
        return []
    saves = [p for p in root.iterdir() if p.suffix == ".save" or ".save." in p.name]
    return sorted(saves, key=lambda p: p.stat().st_mtime)


def load_save(path: str | Path) -> SaveFile:
    """Parse a single save file and return structured models."""
    return SaveFileParser(Path(path)).parse()
