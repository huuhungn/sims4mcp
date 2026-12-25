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

import os
import re
import struct
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from typing import TYPE_CHECKING, Any, BinaryIO

from google.protobuf.message import DecodeError

from sims4mcp.models import (
    Career,
    Household,
    HouseholdFunds,
    Moodlet,
    Relationship,
    SaveFile,
    Sim,
    SimAge,
    SimGender,
    Skill,
)
from sims4mcp.protos import FileSerialization_pb2

if TYPE_CHECKING:
    from sims4mcp.gamedata import GameNames

DBPF_MAGIC = b"DBPF"
DBPF_HEADER_LEN = 96

# Resource types
TYPE_SAVE_GAME_DATA = 0x0000000D

# Relationship tracks of the base game, used when no name index is loaded
FRIENDSHIP_TRACK = 16650
ROMANCE_TRACK = 16651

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
        self._size = path.stat().st_size
        self._entries: list[IndexEntry] = []
        self._fh: BinaryIO | None = None
        self._parse_header()

    def __enter__(self) -> DBPFReader:
        """Keep the file open for many reads (opening a file on a network share is slow)."""
        self._fh = self.path.open("rb")
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def _read(self, offset: int, length: int) -> bytes:
        # Seek instead of loading the file: game packages are large and may sit on a network share.
        if self._fh is not None:
            self._fh.seek(offset)
            return self._fh.read(length)
        with self.path.open("rb") as f:
            f.seek(offset)
            return f.read(length)

    def _parse_header(self) -> None:
        data = self._read(0, DBPF_HEADER_LEN)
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
        if index_offset + index_size > self._size:
            raise ValueError("DBPF index lies outside the file")
        try:
            self._parse_index(self._read(index_offset, index_size), index_count)
        except struct.error:
            raise ValueError("Truncated DBPF index") from None

    def _parse_index(self, data: bytes, count: int) -> None:
        off = 0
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

    def entries(self, type_id: int) -> list[IndexEntry]:
        """Index entries of *type_id*, for callers that read resources one at a time."""
        return [e for e in self._entries if e.type_id == type_id]

    def read(self, entry: IndexEntry) -> bytes:
        """Read and decompress one resource."""
        return self._decompress_entry(entry)

    def get_resources(self, type_id: int) -> list[bytes]:
        """Return all resources matching *type_id*."""
        return [self._decompress_entry(e) for e in self._entries if e.type_id == type_id]

    def _decompress_entry(self, entry: IndexEntry) -> bytes:
        if entry.offset + entry.compressed_size > self._size:
            raise ValueError(f"Resource 0x{entry.type_id:08X} lies outside the file")
        raw = self._read(entry.offset, entry.compressed_size)
        if entry.compression == COMPRESS_NONE:
            out = raw
        elif entry.compression == COMPRESS_ZLIB:
            try:
                out = zlib.decompressobj().decompress(raw, entry.size + 1)
            except zlib.error as exc:
                raise ValueError(f"Resource 0x{entry.type_id:08X}: {exc}") from None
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

    def __init__(self, path: Path, names: GameNames | None = None) -> None:
        self.path = path
        self.names = names
        self._dbpf = DBPFReader(path)

    def read_save_game_data(self) -> FileSerialization_pb2.SaveGameData:
        """Return the raw SaveGameData protobuf message of the save."""
        blobs = self._dbpf.get_resources(TYPE_SAVE_GAME_DATA)
        if len(blobs) != 1:
            raise ValueError(f"Expected one SaveGameData resource, found {len(blobs)}")
        message = FileSerialization_pb2.SaveGameData()
        try:
            message.ParseFromString(blobs[0])
        except DecodeError as exc:
            raise ValueError(f"Damaged SaveGameData: {exc}") from None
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
        sims = [_sim_from_proto(sd, self.names) for sd in sgd.sims]
        names_by_id = {sim.id: sim.full_name for sim in sims}
        female = {sim.id for sim in sims if sim.gender == SimGender.FEMALE}
        relationships = _relationships_by_sim(sgd, names_by_id, female, self.names)
        for sd, sim in zip(sgd.sims, sims, strict=True):
            sim.relationships = relationships.get(sd.sim_id, [])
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


def _hex(tuning_id: int) -> str:
    return f"0x{tuning_id:016X}"


def _name(names: GameNames | None, tuning_id: int) -> str:
    return (names.name(tuning_id) if names else None) or _hex(tuning_id)


def _sim_from_proto(sd: FileSerialization_pb2.SimData, names: GameNames | None) -> Sim:
    attrs = sd.attributes
    death_type = attrs.death_tracker.death_type
    age, gender = AGE_MAP.get(sd.age), GENDER_MAP.get(sd.gender)

    def own(text: str) -> str:
        text = text.replace("{0.SimFirstName}", sd.first_name)
        return _own_text(text, gender == SimGender.FEMALE, age == SimAge.TEEN)

    traits = _traits(attrs.trait_tracker.trait_ids, names)
    groups = {k: [own(t) for t in v] for k, v in traits.items()}
    cause = _ghost_trait(attrs.trait_tracker.trait_ids, names)
    if cause:
        cause = own(cause)
    elif death_type:
        cause = str(death_type)
    elif cause is not None:
        cause = "unknown cause"
    career = _career(attrs.sim_careers.careers, names)
    if career:
        career.name, career.title = own(career.name), career.title and own(career.title)
    moodlets = _moodlets(attrs.commodity_tracker.commodities, names)
    for m in moodlets:
        m.name = own(m.name)
    return Sim(
        id=sd.sim_id,
        first_name=sd.first_name,
        last_name=sd.last_name,
        age=age,
        gender=gender,
        traits=groups["traits"],
        likes=groups["likes"],
        dislikes=groups["dislikes"],
        turn_ons=groups["turn_ons"],
        turn_offs=groups["turn_offs"],
        career=career,
        skills=_skills(attrs.skill_tracker.skills, names),
        moodlets=moodlets,
        money=float(sd.money),
        household_id=sd.household_id or None,
        is_death=bool(death_type),
        death_type=cause,
        mood=_name(names, sd.current_mood) if sd.current_mood else None,
    )


def _traits(trait_ids: Iterable[int], names: GameNames | None) -> dict[str, list[str]]:
    """Split trait ids into the Sim fields traits, likes, dislikes, turn_ons and turn_offs.

    Hidden traits are dropped when names are known; without names every id stays a trait.
    """
    groups: dict[str, list[str]] = {
        k: [] for k in ("traits", "likes", "dislikes", "turn_ons", "turn_offs")
    }
    for t in trait_ids:
        entry = names.entry(t) if names else None
        if entry is None:
            groups["traits"].append(_hex(t))
        elif entry["kind"] == "preference":
            # The game tunes dislikes as preferences named trait_SimPreference_Dislikes_*.
            groups["dislikes" if "_Dislikes_" in entry["tuning"] else "likes"].append(
                _name(names, t)
            )
        elif entry["kind"] == "attraction_preference":
            # Lovestruck attraction traits are named trait_Attraction_*_TurnOn / _TurnOff.
            key = "turn_offs" if entry["tuning"].endswith("_TurnOff") else "turn_ons"
            groups[key].append(_name(names, t))
        elif names and names.is_visible_trait(entry):
            groups["traits"].append(_name(names, t))
    return groups


def _ghost_trait(trait_ids: Iterable[int], names: GameNames | None) -> str | None:
    """The cause of death of a ghost, which a hidden trait names ("Death by Old Age").

    Empty for a ghost without a named cause, None for a Sim that is no ghost.
    """
    cause = None
    for t in trait_ids:
        entry = names.entry(t) if names else None
        if names is None or entry is None:
            continue
        tuning = entry["tuning"].lower()
        if tuning == "trait_isghost":
            cause = ""
        # Type 5 leaves out a curse; the R3 event makes a living Sim a specter for a while.
        elif (
            tuning.startswith("trait_ghost_")
            and tuning != "trait_ghost_r3event"
            and entry.get("trait_type") == 5
        ):
            if names.has_text(t):
                return names.name(t)
            cause = ""
    return cause


def _career(careers: Any, names: GameNames | None) -> Career | None:
    if not careers:
        return None
    c = _main_career(careers, names)
    level = c.user_display_level or c.track_level + 1
    title = None
    track_entry = names.entry(c.track_uid) if names else None
    if track_entry and names:
        # career_levels holds only this track's levels (a branch starts again at 0), so index by
        # track_level; user_display_level counts across the whole career.
        levels = track_entry.get("levels") or []
        if 0 <= c.track_level < len(levels):
            title = names.name(levels[c.track_level])
    return Career(
        name=_name(names, c.track_uid) if track_entry else _name(names, c.career_uid),
        level=level,
        track=_hex(c.track_uid) if c.track_uid else None,
        title=title,
    )


def _main_career(careers: Any, names: GameNames | None) -> Any:
    """The job a Sim works, ahead of school (teens hold a school career plus a part-time job)."""
    if names is not None:
        for c in careers:
            entry = names.entry(c.track_uid)
            if entry is None or "School" not in entry["tuning"]:
                return c
    return careers[0]


def _skills(skills: Any, names: GameNames | None) -> list[Skill]:
    out = []
    for sk in skills:
        entry = names.entry(sk.name_hash) if names else None
        if entry is not None and entry.get("hidden"):
            continue
        level = names.skill_level(sk.name_hash, sk.value) if names else None
        out.append(Skill(name=_name(names, sk.name_hash), level=level, points=sk.value))
    return out


def _moodlets(commodities: Any, names: GameNames | None) -> list[Moodlet]:
    """Commodities that re-apply a buff on load are the Sim's active moodlets."""
    out = []
    for c in commodities:
        if not c.apply_buff_on_start_up:
            continue
        if names is None:
            out.append(Moodlet(id=c.name_hash, name=_hex(c.name_hash)))
            continue
        # Only buffs with a display name show as moodlets; the rest are hidden helpers.
        buff_id = names.buff_for_commodity(c.name_hash) or c.name_hash
        entry = names.entry(buff_id)
        if entry is not None and entry["kind"] == "buff" and names.has_text(buff_id):
            out.append(Moodlet(id=buff_id, name=_name(names, buff_id)))
    return out


_GENDER = re.compile(r"\{([MF])(\d)\.([^}]*)\}")  # game text has both {M0.x}{F0.y} and {F0.y}{M0.x}


def _gendered(text: str, me_female: bool, other_female: bool) -> str:
    """Resolve {M0.he}{F0.she} (token 0, the Sim) and {M1.x}{F1.y} (token 1, the other Sim)."""
    return _GENDER.sub(
        lambda m: m[3] if (m[1] == "F") == (me_female if m[2] == "0" else other_female) else "",
        text,
    )


# "{T0.Mess Around}{DAE0.WooHoo}": the first text is for a teen Sim, the second for an older one.
_AGE_PAIR = re.compile(r"\{T0\.([^}]*)\}\{DAE0\.([^}]*)\}")


def _own_text(text: str, female: bool, teen: bool) -> str:
    """Resolve the tokens in a name on the Sim's own profile and drop its style tags."""
    text = _AGE_PAIR.sub(lambda m: m[1] if teen else m[2], _gendered(text, female, female))
    return re.sub(r"</?(?:i|b|font)\b[^>]*>", "", text)


def _add_bits(
    r: Relationship,
    bit_ids: Iterable[int],
    names: GameNames,
    me_female: bool,
    other_female: bool,
    own: bool,
) -> None:
    """Sort bits into plain bits, attraction, satisfaction and sentiments by tuning name.

    Attraction, satisfaction and sentiments are one Sim's feelings, so they are read only from
    that Sim's own bits (*own*), never from the shared ones.
    """
    for b in bit_ids:
        entry = names.entry(b)
        if entry is None or not names.has_text(b):
            continue
        text = _gendered(names.name(b) or "", me_female, other_female)
        tuning = entry["tuning"].lower()
        feeling = tuning.startswith(("sentimentbit_", "relbit_attraction_", "relbit_relsat_"))
        if feeling and not own:
            continue
        if tuning.startswith("sentimentbit_"):  # tuned invisible, but the game lists sentiments
            if text not in r.sentiments:
                r.sentiments.append(text)
        elif tuning.startswith(("relbit_attraction_", "relbit_relsat_")):
            # Neutral is the default for nearly every pair, so only a real feeling is kept.
            if "_neutral" not in tuning:
                if tuning.startswith("relbit_attraction_"):
                    r.attraction = text
                else:
                    r.satisfaction = text
        elif names.is_visible_bit(b) and text not in r.bits:
            r.bits.append(text)


def _relationships_by_sim(
    sgd: FileSerialization_pb2.SaveGameData,
    sim_names: dict[int, str],
    female: set[int],
    names: GameNames | None,
) -> dict[int, list[Relationship]]:
    friendship = (names.friendship_track if names else None) or FRIENDSHIP_TRACK
    romance = (names.romance_track if names else None) or ROMANCE_TRACK
    out: dict[int, list[Relationship]] = {}
    for rel in sgd.save_slot.gameplay_data.relationship_service.relationships:
        data = rel.bidirectional_relationship_data
        tracks = {t.track_id: t.value for t in data.tracks}
        # sim_a_relationship_data holds A's own bits about B (e.g. "B is my daughter"), and the
        # reverse for B.
        sides = (
            (rel.sim_id_a, rel.sim_id_b, rel.sim_a_relationship_data),
            (rel.sim_id_b, rel.sim_id_a, rel.sim_b_relationship_data),
        )
        for me, other, own in sides:
            if other not in sim_names:
                continue
            r = Relationship(
                sim_id=other,
                sim_name=sim_names[other],
                friendship=tracks.get(friendship, 0.0),
                romance=tracks.get(romance, 0.0),
            )
            if names:
                me_f, other_f = me in female, other in female
                _add_bits(r, data.bits, names, me_f, other_f, own=False)
                _add_bits(r, own.bits, names, me_f, other_f, own=True)
            out.setdefault(me, []).append(r)
    return out


# "Slot_00000002.save" and its backups "Slot_00000002.save.ver0"; not a "x.save.tmp".
_SAVE_NAME = re.compile(r"\.save(\.ver\d+)?$", re.IGNORECASE)


def default_save_dir() -> Path:
    """SIMS4MCP_SAVE_DIR, else the game's own save folder."""
    env = os.environ.get("SIMS4MCP_SAVE_DIR")
    if env:
        return Path(env)
    return Path.home() / "Documents" / "Electronic Arts" / "The Sims 4" / "saves"


def find_saves(search_path: Path | None = None) -> list[Path]:
    """Locate Sims 4 save files, oldest first, so callers take the newest with [-1]."""
    root = search_path or default_save_dir()
    found = []
    try:
        for p in root.iterdir():
            if not _SAVE_NAME.search(p.name):
                continue
            try:
                info = p.stat()
            except OSError:  # the game renames its backups while it saves
                continue
            if S_ISREG(info.st_mode):
                found.append((info.st_mtime, p))
    except OSError:  # no such folder, or it cannot be listed
        return []
    return [p for _, p in sorted(found, key=lambda item: item[0])]


def load_save(path: str | Path, names: GameNames | None = None) -> SaveFile:
    """Parse a single save file; names default to the built index when there is one."""
    if names is None:
        from sims4mcp.gamedata import GameNames  # gamedata imports this module

        names = GameNames.load()
    return SaveFileParser(Path(path), names).parse()
