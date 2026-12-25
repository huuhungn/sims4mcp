from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from sims4mcp.protos import FileSerialization_pb2

COMPRESS_NONE = 0x0000
COMPRESS_ZLIB = 0x5A42
COMPRESS_INTERNAL = 0xFFFF


def refpack_literal(data: bytes) -> bytes:
    """Encode *data* as a RefPack stream of literal blocks only (no back-references)."""
    out = bytearray([0x10, 0xFB]) + len(data).to_bytes(3, "big")
    pos = 0
    while len(data) - pos >= 4:
        chunk = min(112, (len(data) - pos) // 4 * 4)
        out.append(0xE0 | ((chunk - 4) >> 2))
        out += data[pos : pos + chunk]
        pos += chunk
    out.append(0xFC | (len(data) - pos))
    out += data[pos:]
    return bytes(out)


def make_dbpf_v2(
    resources: list[tuple[int, bytes]] | list[tuple[int, bytes, int]],
    compression: int = COMPRESS_NONE,
) -> bytes:
    """Build a DBPF v2.1 package laid out like the game's: header, data, index.

    A resource is (type, content) with instance ids 1, 2, ... or (type, content, instance).
    """
    body = bytearray()
    entries = []
    for i, res in enumerate(resources):
        type_id, content = res[0], res[1]
        instance = res[2] if len(res) > 2 else i + 1
        if compression == COMPRESS_ZLIB:
            stored = zlib.compress(content)
        elif compression == COMPRESS_INTERNAL:
            stored = refpack_literal(content)
        else:
            stored = content
        entries.append((type_id, instance, 96 + len(body), len(stored), len(content)))
        body += stored
    index = bytearray(struct.pack("<II", 0x2, 0))  # flags: constant group 0
    for type_id, instance, offset, csize, size in entries:
        index += struct.pack(
            "<IIIIIIHH", type_id, 0, instance, offset, csize | 0x80000000, size, compression, 1
        )
    header = bytearray(96)
    header[0:4] = b"DBPF"
    struct.pack_into("<II", header, 4, 2, 1)
    struct.pack_into("<III", header, 36, len(entries), 0, len(index))
    struct.pack_into("<I", header, 60, 3)
    struct.pack_into("<Q", header, 64, 96 + len(body))
    return bytes(header + body + index)


def make_save_game_data() -> bytes:
    sgd = FileSerialization_pb2.SaveGameData()
    sgd.save_slot.slot_name = "Test Slot"
    sgd.save_slot.active_household_id = 1
    hh = sgd.households.add(household_id=1, name="Test Family", money=20000, is_player=True)
    hh.sims.ids.append(1001)
    sim = sgd.sims.add(
        sim_id=1001, household_id=1, first_name="Jane", last_name="Doe", age=32, gender=8192
    )
    sim.attributes.trait_tracker.trait_ids.extend([0x216AE, 0x2386, 0x3001, 0x3002, 0x3003, 0x3004])
    # A school career ahead of the job; on the branch track, display level 7 is branch level 2.
    sim.attributes.sim_careers.careers.add(career_uid=0xA00, track_uid=0xE00, user_display_level=1)
    sim.attributes.sim_careers.careers.add(
        career_uid=0xABC, track_uid=0xDEF, track_level=2, user_display_level=7
    )
    sim.attributes.skill_tracker.skills.add(name_hash=0x5001, value=1540.0)
    sim.attributes.commodity_tracker.commodities.add(
        name_hash=0x6001, value=10, apply_buff_on_start_up=True
    )
    sim.attributes.commodity_tracker.commodities.add(name_hash=0x6002, value=50)  # a motive
    sim.current_mood = 0x7001
    sgd.households.add(household_id=2, name="Roe").sims.ids.append(1002)
    sgd.sims.add(
        sim_id=1002, household_id=2, first_name="Bob", last_name="Roe", age=32, gender=4096
    )
    rel = sgd.save_slot.gameplay_data.relationship_service.relationships.add(
        sim_id_a=1001, sim_id_b=1002
    )
    rel.bidirectional_relationship_data.tracks.add(track_id=16650, value=72.0)
    rel.bidirectional_relationship_data.tracks.add(track_id=16651, value=-10.0)
    # 0x8007 (a sentiment) in the shared bits must not count as either Sim's feeling.
    rel.bidirectional_relationship_data.bits.extend([0x8001, 0x8002, 0x8007])
    rel.sim_a_relationship_data.bits.extend([0x8003, 0x8005, 0x8006, 0x8007])  # Jane's own view
    rel.sim_b_relationship_data.bits.extend([0x8004, 0x8008, 0x8009])  # Bob's own view of Jane
    return sgd.SerializeToString()


@pytest.fixture(autouse=True)
def _no_user_name_index(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep tests independent of a name index built on this machine."""
    monkeypatch.setenv("SIMS4MCP_NAMES", str(tmp_path_factory.mktemp("names") / "none.json"))


@pytest.fixture
def minimal_save(tmp_path: Path) -> Path:
    p = tmp_path / "test_save.save"
    p.write_bytes(make_dbpf_v2([(0xD, make_save_game_data())], COMPRESS_INTERNAL))
    return p


@pytest.fixture
def unnamed_save(tmp_path: Path) -> Path:
    """The minimal save plus an NPC named only by a string key and a pet with no last name."""
    sgd = FileSerialization_pb2.SaveGameData()
    sgd.ParseFromString(make_save_game_data())
    sgd.sims.add(sim_id=1003, household_id=2, full_name_key=123, age=32)
    sgd.sims.add(sim_id=1004, household_id=2, first_name="Doc", age=32)
    sgd.save_slot.gameplay_data.relationship_service.relationships.add(sim_id_a=1001, sim_id_b=1003)
    p = tmp_path / "unnamed.save"
    p.write_bytes(make_dbpf_v2([(0xD, sgd.SerializeToString())]))
    return p
