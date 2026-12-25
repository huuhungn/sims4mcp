from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest
from conftest import (
    COMPRESS_INTERNAL,
    COMPRESS_ZLIB,
    make_dbpf_v2,
    make_save_game_data,
    refpack_literal,
)

from sims4mcp.models import SimAge, SimGender
from sims4mcp.parser import (
    DBPFReader,
    SaveFileParser,
    find_saves,
    load_save,
    refpack_decompress,
)


class TestRefPack:
    def test_literal_roundtrip(self) -> None:
        data = bytes(range(256)) * 3 + b"xyz"
        assert refpack_decompress(refpack_literal(data)) == data

    def test_back_reference_overlapping(self) -> None:
        # 1 literal "a" carried by a 2-byte copy block, then copy 9 bytes from distance 1
        # b0 = 0b0_00_110_01: plain 1, copy (6 + 3) = 9, dist high bits 0; b1 = 0 -> dist 1
        stream = bytes([0x10, 0xFB, 0, 0, 10, 0b00011001, 0x00]) + b"a" + bytes([0xFC])
        assert refpack_decompress(stream) == b"a" * 10

    def test_block_b_and_c(self) -> None:
        literal = bytes([0xE0]) + b"wxyz"  # Block D: 4 literals
        # Block B (0b10): b0 -> copy 4; b1 top bits -> 1 literal "d"; b2 -> dist 4
        block_b = bytes([0x80, 0x40, 0x03]) + b"d"
        # Block C (0b110): no literals; b1,b2 -> dist 8; b3 -> copy 5
        block_c = bytes([0xC0, 0x00, 0x07, 0x00])
        body = literal + block_b + block_c + bytes([0xFC])
        expected = b"wxyz" + b"d" + b"xyzd" + b"xyzdx"
        stream = bytes([0x10, 0xFB]) + len(expected).to_bytes(3, "big") + body
        assert refpack_decompress(stream) == expected

    def test_truncated_raises_value_error(self) -> None:
        stream = refpack_literal(b"abcdefgh")[:-4]
        with pytest.raises(ValueError):
            refpack_decompress(stream)

    def test_size_mismatch_raises(self) -> None:
        stream = bytearray(refpack_literal(b"abcd"))
        stream[4] = 9
        with pytest.raises(ValueError, match="size mismatch"):
            refpack_decompress(bytes(stream))

    def test_rejects_non_refpack(self) -> None:
        with pytest.raises(ValueError, match="Not a RefPack"):
            refpack_decompress(b"\x78\x9c\x00\x00\x00")


class TestDBPFReader:
    def test_rejects_non_dbpf_magic(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.save"
        p.write_bytes(b"NOTA" + b"\x00" * 92)
        with pytest.raises(ValueError, match="Not a DBPF file"):
            DBPFReader(p)

    def test_rejects_v1_header(self, tmp_path: Path) -> None:
        p = tmp_path / "v1.save"
        p.write_bytes(b"DBPF" + struct.pack("<II", 1, 0) + b"\x00" * 84)
        with pytest.raises(ValueError, match="Unsupported DBPF version"):
            DBPFReader(p)

    def test_empty_index(self, tmp_path: Path) -> None:
        p = tmp_path / "empty.save"
        p.write_bytes(make_dbpf_v2([]))
        assert DBPFReader(p)._entries == []

    def test_resource_outside_file_raises(self, tmp_path: Path) -> None:
        raw = bytearray(make_dbpf_v2([(0xD, b"payload")]))
        index_off = struct.unpack_from("<Q", raw, 64)[0]
        struct.pack_into("<I", raw, index_off + 8 + 12, 10_000)  # entry offset field
        p = tmp_path / "bad_offset.save"
        p.write_bytes(bytes(raw))
        with pytest.raises(ValueError, match="outside the file"):
            DBPFReader(p).get_resource(0xD)

    def test_truncated_index_raises_value_error(self, tmp_path: Path) -> None:
        raw = bytearray(make_dbpf_v2([(0xD, b"payload")]))
        struct.pack_into("<I", raw, 36, 50)  # claim 50 entries
        p = tmp_path / "bad_count.save"
        p.write_bytes(bytes(raw))
        with pytest.raises(ValueError, match="Truncated DBPF index"):
            DBPFReader(p)

    @pytest.mark.parametrize("compression", [0, COMPRESS_ZLIB, COMPRESS_INTERNAL])
    def test_resource_roundtrip(self, tmp_path: Path, compression: int) -> None:
        content = b"hello world, hello world, hello world"
        p = tmp_path / "single.save"
        p.write_bytes(make_dbpf_v2([(0x12345678, content), (0xD, b"other")], compression))
        reader = DBPFReader(p)
        assert len(reader._entries) == 2
        assert reader.get_resource(0x12345678) == content
        assert reader.get_resources(0xD) == [b"other"]
        assert reader.get_resource(0xBBBBBBBB) is None


class TestSaveFileParser:
    def test_parse_minimal_save(self, minimal_save: Path) -> None:
        sf = load_save(minimal_save)
        assert sf.name == "test_save"
        assert sf.slot_name == "Test Slot"
        assert sf.active_household_id == 1
        assert [h.name for h in sf.households] == ["Test Family", "Roe"]
        hh = sf.households[0]
        assert hh.name == "Test Family"
        assert hh.funds is not None and hh.funds.simoleons == 20000
        assert hh.is_player

    def test_parse_sim_in_save(self, minimal_save: Path) -> None:
        sim = load_save(minimal_save).sims[0]
        assert (sim.id, sim.first_name, sim.last_name) == (1001, "Jane", "Doe")
        assert sim.age == SimAge.ADULT
        assert sim.gender == SimGender.FEMALE
        assert sim.traits[:2] == ["0x00000000000216AE", "0x0000000000002386"]
        assert len(sim.traits) == 6  # without names, preferences are not told apart from traits
        # Without names the school career cannot be told apart, so the first career is shown.
        assert sim.career is not None and sim.career.level == 1
        assert sim.household_id == 1

    def test_zlib_save(self, tmp_path: Path) -> None:
        p = tmp_path / "z.save"
        p.write_bytes(make_dbpf_v2([(0xD, make_save_game_data())], COMPRESS_ZLIB))
        assert load_save(p).sims[0].first_name == "Jane"

    def test_parse_save_no_resources(self, tmp_path: Path) -> None:
        p = tmp_path / "empty.save"
        p.write_bytes(make_dbpf_v2([]))
        sf = load_save(p)
        assert sf.name == "empty"
        assert sf.households == []

    def test_missing_save_game_data_raises(self, tmp_path: Path) -> None:
        p = tmp_path / "nosgd.save"
        p.write_bytes(make_dbpf_v2([(0x6, b"zone")]))
        with pytest.raises(ValueError, match="Expected one SaveGameData"):
            load_save(p)


def test_sims_without_a_full_name(unnamed_save: Path) -> None:
    sf = load_save(unnamed_save)
    assert [s.full_name for s in sf.households[1].sims] == ["Bob Roe", "(unnamed)", "Doc"]
    jane = sf.households[0].sims[0]
    assert "(unnamed)" in [r.sim_name for r in jane.relationships]


@pytest.mark.skipif(
    not os.environ.get("SIMS4MCP_REAL_SAVE"), reason="set SIMS4MCP_REAL_SAVE to a real .save"
)
def test_real_save() -> None:
    path = Path(os.environ["SIMS4MCP_REAL_SAVE"])
    sf = load_save(path)
    assert sf.households and sf.sims
    # Some NPCs have no first name, only a string key for the whole name.
    raw = SaveFileParser(path).read_save_game_data()
    assert all(sd.first_name or sd.full_name_key for sd in raw.sims)
    assert all(s.full_name.strip() for s in sf.sims)
    assert any(h.is_player for h in sf.households)


class TestFindSaves:
    def test_find_saves_returns_empty_for_nonexistent(self, tmp_path: Path) -> None:
        assert find_saves(tmp_path / "nope") == []

    def test_find_saves_finds_save_files(self, tmp_path: Path) -> None:
        (tmp_path / "slot_00000001.save").write_bytes(b"x")
        (tmp_path / "slot_00000002.save.ver1").write_bytes(b"x")
        (tmp_path / "not_a_save.txt").write_bytes(b"x")
        result = find_saves(tmp_path)
        assert len(result) == 2

    def test_find_saves_newest_last(self, tmp_path: Path) -> None:
        newest = tmp_path / "Slot_00000001.save"
        older = tmp_path / "Slot_00000009.save.ver2"
        newest.write_bytes(b"x")
        older.write_bytes(b"x")
        os.utime(older, (1_000_000, 1_000_000))
        assert find_saves(tmp_path)[-1] == newest

    def test_find_saves_uses_env_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        (tmp_path / "Slot_00000001.save").write_bytes(b"x")
        monkeypatch.setenv("SIMS4MCP_SAVE_DIR", str(tmp_path))
        assert [p.name for p in find_saves()] == ["Slot_00000001.save"]

    def test_find_saves_defaults_to_documents(self) -> None:
        assert isinstance(find_saves(), list)


def test_find_saves_skips_what_is_not_a_readable_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.save", "a.save.ver0", "a.save.tmp", "gone.save"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "folder.save").mkdir()
    real = Path.stat

    def stat(self: Path, **kwargs: bool) -> os.stat_result:
        if self.name == "gone.save":  # renamed between the listing and the look at it
            raise FileNotFoundError(self)
        return real(self, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    assert sorted(p.name for p in find_saves(tmp_path)) == ["a.save", "a.save.ver0"]
