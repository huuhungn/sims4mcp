from __future__ import annotations

import struct
from pathlib import Path

import pytest
from conftest import make_dbpf_v2, make_save_game_data

from sims4mcp.gamedata import SIMDATA, STBL, GameNames, build_names, stbl_entries, tuning_hash
from sims4mcp.parser import COMPRESS_DELETED, load_save
from sims4mcp.protos import FileSerialization_pb2
from sims4mcp.report import sim_lines
from sims4mcp.simdata import SimData


def make_names() -> GameNames:
    return GameNames(
        {
            "skill_levels": {"0": [100, 1000, 1680]},
            "friendship_track": 16650,
            "romance_track": 16651,
            "tuning": {
                str(0x216AE): {
                    "kind": "trait",
                    "tuning": "trait_Cheerful",
                    "key": 1,
                    "trait_type": 0,
                    "en": "Cheerful",
                    "vi": "Vui Vẻ",
                },
                str(0x2386): {
                    "kind": "trait",
                    "tuning": "trait_WalkStyle",
                    "key": 2,
                    "trait_type": 2,
                    "en": "Walk",
                },
                str(0xDEF): {
                    "kind": "career_track",
                    "tuning": "career_Painter",
                    "key": 3,
                    "en": "Painter",
                    "levels": [0x901, 0x902, 0x903],
                },
                str(0x903): {"kind": "career_level", "tuning": "lvl3", "key": 4, "en": "Artist"},
                str(0xE00): {"kind": "career_track", "tuning": "career_HighSchool", "key": 10},
                str(0x3001): {
                    "kind": "preference",
                    "tuning": "trait_SimPreference_Likes_Pink",
                    "key": 11,
                    "en": "Likes Pink",
                },
                str(0x3003): {
                    "kind": "attraction_preference",
                    "tuning": "trait_Attraction_RomanceStyles_GiftGiving_TurnOn",
                    "key": 20,
                    "trait_type": 22,
                    "en": "Gift Giving",
                },
                str(0x3004): {
                    "kind": "attraction_preference",
                    "tuning": "trait_Attraction_Fashion_Preppy_TurnOff",
                    "key": 21,
                    "trait_type": 23,
                    "en": "Preppy",
                },
                str(0x3002): {
                    "kind": "preference",
                    "tuning": "trait_SimPreference_Dislikes_Comedy",
                    "key": 12,
                    "en": "Dislikes Comedy",
                },
                str(0x5001): {
                    "kind": "skill",
                    "tuning": "Major_Charisma",
                    "key": 5,
                    "skill_level_type": 0,
                    "en": "Charisma",
                    "vi": "Thần Thái",
                },
                str(0x9001): {"kind": "buff", "tuning": "Buff_Happy", "key": 6, "en": "Happy"},
                str(0x7001): {"kind": "mood", "tuning": "Mood_Happy", "key": 7, "vi": "Vui"},
                str(0x6001): {
                    "kind": "commodity",
                    "tuning": "commodity_Hidden",
                    "key": 0,
                },
                str(0x8002): {
                    "kind": "relationship_bit",
                    "tuning": "bit_Debug",
                    "key": 9,
                    "visible": False,
                    "en": "Debug (DNT)",
                },
                str(0x8005): {
                    "kind": "relationship_bit",
                    "tuning": "relBit_Attraction_5_Actor_VeryAttractedTo_Target",
                    "key": 15,
                    "vi": "Rất Hấp Dẫn",
                },
                str(0x8006): {
                    "kind": "relationship_bit",
                    "tuning": "relBit_RelSat_3_Actor_NeutralWith_Target",
                    "key": 16,
                    "vi": "Ổn",
                },
                str(0x8007): {
                    "kind": "relationship_bit",
                    "tuning": "sentimentBit_Actor_HurtBy_Target_ST_generic",
                    "key": 17,
                    "visible": False,
                    "vi": "Tổn Thương",
                },
                str(0x8008): {
                    "kind": "relationship_bit",
                    "tuning": "relBit_RelSat_1_Actor_VeryUnsatisfiedWith_Target",
                    "key": 18,
                    "vi": "Rất Không Hài Lòng",
                },
                str(0x8009): {
                    "kind": "relationship_bit",
                    "tuning": "SentimentBit_Actor_EnamoredBy_Target_ST_opposites",
                    "key": 19,
                    "visible": False,
                    "vi": "Sức hút Trái ngược",
                },
                str(0x8003): {
                    "kind": "relationship_bit",
                    "tuning": "family_Target_IsSiblingOf_Actor",
                    "key": 13,
                    "vi": "{M1.Anh}{F1.Chị}",
                },
                str(0x8004): {
                    "kind": "relationship_bit",
                    "tuning": "family_Target_IsSiblingOf_Actor_2",
                    "key": 14,
                    "vi": "{M1.Anh}{F1.Chị} của {M0.cậu ấy}{F0.cô ấy}",
                },
                str(0x8001): {
                    "kind": "relationship_bit",
                    "tuning": "bit_Friend",
                    "key": 8,
                    "en": "Friend",
                    "vi": "Bạn",
                },
            },
        }
    )


def test_gendered_text() -> None:
    from sims4mcp.parser import _gendered

    text = "{M1.Anh}{F1.Chị} của {M0.cậu ấy}{F0.cô ấy}"
    assert _gendered(text, me_female=True, other_female=False) == "Anh của cô ấy"
    assert _gendered("{F0.Mẹ}{M0.Bố} Nội Trợ", me_female=True, other_female=False) == "Mẹ Nội Trợ"
    assert _gendered("{F0.Mẹ}{M0.Bố} Nội Trợ", me_female=False, other_female=True) == "Bố Nội Trợ"
    assert _gendered("Bạn Tốt", me_female=False, other_female=True) == "Bạn Tốt"


def test_tokens_in_a_sims_own_names(tmp_path: Path) -> None:
    names = make_names()
    names.tuning[str(0x903)]["en"] = "{M0.Delivery Boy}{F0.Delivery Girl}"
    names.tuning[str(0xDEF)]["en"] = "{F0.Mum}{M0.Dad} at Home"
    # The hidden commodity becomes a moodlet with a name of its own.
    names.tuning[str(0x6001)] = {
        "kind": "buff",
        "tuning": "Buff_Fate",
        "key": 5,
        "en": "<b>Fate</b> of {0.SimFirstName}: <font color='#8B0000'>{M0.his}{F0.her}</font>",
    }
    names.tuning[str(0x3003)]["en"] = "Romance <i>(not {T0.Mess Around}{DAE0.WooHoo})</i>"
    p = tmp_path / "tokens.save"
    p.write_bytes(make_dbpf_v2([(0xD, make_save_game_data())]))
    jane = next(s for s in load_save(p, names).sims if s.first_name == "Jane")  # adult woman
    assert jane.career is not None
    assert (jane.career.name, jane.career.title) == ("Mum at Home", "Delivery Girl")
    assert [m.name for m in jane.moodlets] == ["Fate of Jane: her"]
    assert jane.turn_ons == ["Romance (not WooHoo)"]


@pytest.mark.parametrize(
    ("number", "traits", "status"),
    [
        (65, [0x2386, 0x3101], "Deceased (Death by Old Age)"),
        (65, [0x2386], "Deceased (65)"),
        (0, [0x3101], "Ghost (Death by Old Age)"),
        (0, [0x3102], None),  # a ghost power is not a cause of death
        (0, [0x3103], None),  # nor is an event that turns a living Sim into a specter
        (0, [0x3104], None),  # nor is a curse
        (65, [0x3103, 0x3104, 0x3105, 0x3101], "Deceased (Death by Old Age)"),
        (0, [0x3105], "Ghost (unknown cause)"),
        (0, [0x3106], "Ghost (unknown cause)"),
        (70, [0x3105], "Deceased (70)"),
    ],
)
def test_cause_of_death(tmp_path: Path, number: int, traits: list[int], status: str | None) -> None:
    names = make_names()
    for tid, tuning, text, trait_type in (
        (0x3101, "trait_ghost_OldAge", "Death by Old Age", 5),
        (0x3102, "trait_GhostPowers_Manifested", "Powers", 5),
        (0x3103, "trait_Ghost_R3Event", "Temporary Specter", 5),
        (0x3104, "trait_Ghost_Curses_NightStalker_Stalker", "Night Wraith", 4),
        (0x3105, "trait_Ghost_UrbanMyth", "", 5),
        (0x3106, "trait_IsGhost", "Ghost", 5),
    ):
        names.tuning[str(tid)] = {
            "kind": "trait",
            "tuning": tuning,
            "key": 1,
            "trait_type": trait_type,
            "en": text,
        }
    save = FileSerialization_pb2.SaveGameData()
    save.ParseFromString(make_save_game_data())
    attributes = next(s for s in save.sims if s.first_name == "Jane").attributes
    attributes.death_tracker.death_type = number
    attributes.trait_tracker.trait_ids[:] = traits
    p = tmp_path / "ghost.save"
    p.write_bytes(make_dbpf_v2([(0xD, save.SerializeToString())]))
    lines = sim_lines(next(s for s in load_save(p, names).sims if s.first_name == "Jane"))
    assert [x for x in lines if "Status:" in x] == ([f"  Status:   {status}"] if status else [])


def test_tokens_for_a_teen_boy(tmp_path: Path) -> None:
    names = make_names()
    names.tuning[str(0x3003)]["en"] = "{M0.His}{F0.Her} {T0.Mess Around}{DAE0.WooHoo}"
    save = FileSerialization_pb2.SaveGameData()
    save.ParseFromString(make_save_game_data())
    sim = next(s for s in save.sims if s.first_name == "Jane")
    sim.age, sim.gender = 8, 4096  # a teen boy
    p = tmp_path / "teen.save"
    p.write_bytes(make_dbpf_v2([(0xD, save.SerializeToString())]))
    jane = next(s for s in load_save(p, names).sims if s.first_name == "Jane")
    assert jane.turn_ons == ["His Mess Around"]


def test_tuning_hash_is_fnv1_64() -> None:
    assert tuning_hash("a") == 0xAF63BD4C8601B7BE  # FNV-1 64 test vector
    assert tuning_hash("A") == tuning_hash("a")


def test_name_prefers_translation() -> None:
    names = make_names()
    assert names.name(0x216AE) == "Vui Vẻ"
    assert names.name(0x2386) == "Walk"
    assert names.name(0x1234) is None


def test_broken_index_is_ignored(tmp_path: Path) -> None:
    bad = tmp_path / "names.json"
    bad.write_text("{not json", encoding="utf-8")
    assert GameNames.load(bad) is None


@pytest.mark.parametrize(
    "text",
    [
        '{"tuning": []}',
        '{"tuning": {"1": 5}}',
        '{"tuning": {"1": {"kind": "buff"}}}',
        '{"tuning": {"1": {"tuning": "x"}}}',
        '{"tuning": {"1": {"kind": "buff", "tuning": null}}}',
        '{"skill_levels": []}',
    ],
)
def test_wrong_shaped_index_is_ignored(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    bad = tmp_path / "names.json"
    bad.write_text(text, encoding="utf-8")
    assert GameNames.load(bad) is None
    assert "ignoring name index" in capsys.readouterr().err


def test_skill_level_is_cumulative() -> None:
    names = make_names()
    assert names.skill_level(0x5001, 99) == 0
    assert names.skill_level(0x5001, 100) == 1
    assert names.skill_level(0x5001, 1540) == 2
    assert names.skill_level(0x5001, 99999) == 3


def test_buff_for_commodity_uses_tuning_hash() -> None:
    names = make_names()
    assert names.buff_for_commodity(tuning_hash("Buff_Happy")) == 0x9001
    assert names.buff_for_commodity(1) is None


def test_save_with_names(tmp_path: Path) -> None:
    p = tmp_path / "named.save"
    p.write_bytes(make_dbpf_v2([(0xD, make_save_game_data())]))
    jane = next(s for s in load_save(p, make_names()).sims if s.first_name == "Jane")
    assert jane.traits == ["Vui Vẻ"]  # the walk style trait is not a personality trait
    assert jane.career is not None
    assert (jane.career.name, jane.career.level, jane.career.title) == ("Painter", 7, "Artist")
    assert (jane.likes, jane.dislikes) == (["Likes Pink"], ["Dislikes Comedy"])
    assert (jane.turn_ons, jane.turn_offs) == (["Gift Giving"], ["Preppy"])
    assert "  Turn-offs: Preppy" in sim_lines(jane)
    assert [(s.name, s.level) for s in jane.skills] == [("Thần Thái", 2)]
    assert jane.mood == "Vui"
    assert jane.moodlets == []  # neither the motive nor the hidden commodity is a moodlet
    rel = jane.relationships[0]
    assert (rel.sim_name, rel.friendship, rel.romance, rel.bits) == (
        "Bob Roe",
        72.0,
        -10.0,
        ["Bạn", "Anh"],  # the shared bit, then Jane's own bit about Bob (male)
    )
    assert (rel.attraction, rel.satisfaction, rel.sentiments) == (
        "Rất Hấp Dẫn",
        None,
        ["Tổn Thương"],
    )
    assert (
        "    Bob Roe: +72 / -10 [Bạn, Anh] · attraction: Rất Hấp Dẫn · sentiments: Tổn Thương"
        in (sim_lines(jane))
    )
    bob = next(s for s in load_save(p, make_names()).sims if s.first_name == "Bob")
    bob_rel = bob.relationships[0]
    assert bob_rel.bits == ["Bạn", "Chị của cậu ấy"]
    assert (bob_rel.attraction, bob_rel.satisfaction, bob_rel.sentiments) == (
        None,
        "Rất Không Hài Lòng",
        ["Sức hút Trái ngược"],
    )


def test_save_without_names_keeps_ids(tmp_path: Path) -> None:
    p = tmp_path / "plain.save"
    p.write_bytes(make_dbpf_v2([(0xD, make_save_game_data())]))
    jane = next(s for s in load_save(p).sims if s.first_name == "Jane")
    assert jane.skills[0].name == "0x0000000000005001" and jane.skills[0].level is None
    assert jane.relationships[0].friendship == 72.0  # base game track ids


def make_stbl(entries: list[tuple[int, str]]) -> bytes:
    body = b"".join(struct.pack("<IBH", k, 0, len(t.encode())) + t.encode() for k, t in entries)
    return b"STBL" + struct.pack("<HBQHI", 5, 0, len(entries), 0, len(body)) + body


def test_stbl_entries() -> None:
    data = make_stbl([(0x10, "Vui Vẻ"), (0x20, "")])
    assert list(stbl_entries(data)) == [(0x10, "Vui Vẻ"), (0x20, "")]


def make_simdata() -> bytes:
    """One schema'd table (Trait row: display_name LocKey, trait_type int64) plus a uint32 array."""
    out = bytearray(b"DATA" + struct.pack("<I", 0x101) + bytes(16))
    tables_at, schemas_at, cols_at, names_at = 24, 24 + 56, 80 + 24, 104 + 60
    strings = b"trait_Cheerful\0Trait\0display_name\0trait_type\0levels\0"
    rows_at = names_at + len(strings)
    out += bytes(rows_at - len(out))

    def rel(at: int, target: int) -> None:
        struct.pack_into("<i", out, at, target - at)

    rel(8, tables_at)
    struct.pack_into("<i", out, 12, 2)
    rel(16, schemas_at)
    struct.pack_into("<i", out, 20, 1)
    out[names_at:rows_at] = strings
    s_name, s_schema = names_at, names_at + 15
    s_col1, s_col2, s_col3 = names_at + 21, names_at + 34, names_at + 45
    # row: display_name u32 @0, pad, trait_type i64 @8, levels vector @16 (rel i32 + count)
    row = rows_at
    array_at = row + 24
    out += bytes(24 + 8)
    struct.pack_into("<I", out, row, 0xABCD)
    struct.pack_into("<q", out, row + 8, 0)
    rel(row + 16, array_at)
    struct.pack_into("<I", out, row + 20, 2)
    struct.pack_into("<II", out, array_at, 7, 9)
    # table 0 (schema'd), table 1 (uint32 array)
    t0, t1 = tables_at, tables_at + 28
    rel(t0, s_name)
    rel(t0 + 8, schemas_at)
    struct.pack_into("<II", out, t0 + 12, 13, 24)
    rel(t0 + 20, row)
    struct.pack_into("<I", out, t0 + 24, 1)
    struct.pack_into("<i", out, t1, -0x80000000)
    struct.pack_into("<i", out, t1 + 8, -0x80000000)
    struct.pack_into("<II", out, t1 + 12, 7, 4)
    rel(t1 + 20, array_at)
    struct.pack_into("<I", out, t1 + 24, 2)
    # schema with three columns
    rel(schemas_at, s_schema)
    rel(schemas_at + 16, cols_at)
    struct.pack_into("<I", out, schemas_at + 20, 3)
    for i, (name_at, ctype, off) in enumerate([(s_col1, 20, 0), (s_col2, 8, 8), (s_col3, 14, 16)]):
        c = cols_at + i * 20
        rel(c, name_at)
        struct.pack_into("<HHI", out, c + 8, ctype, 0, off)
    return bytes(out)


def test_simdata_row_and_vector() -> None:
    sd = SimData(make_simdata())
    head = sd.tables[0]
    assert (head.name, head.schema) == ("trait_Cheerful", "Trait")
    row = sd.row(head)
    assert row["display_name"] == 0xABCD and row["trait_type"] == 0
    assert sd.vector(row["levels"]) == [7, 9]


def test_build_names_from_game_folder(tmp_path: Path) -> None:
    game = tmp_path / "game"
    sim_dir = game / "Data" / "Simulation"
    sim_dir.mkdir(parents=True)
    # trait_Cheerful (display_name key 0xABCD) moved from EP01 to the base game: the EP01 delta
    # deletes EP01's copy. It also deletes 0x5555, which only EP01 had.
    (sim_dir / "SimulationFullBuild0.package").write_bytes(
        make_dbpf_v2([(SIMDATA, make_simdata(), 0x216AE)])
    )
    (game / "EP01").mkdir()
    (game / "EP01" / "SimulationFullBuild0.package").write_bytes(
        make_dbpf_v2([(SIMDATA, make_simdata(), 0x216AE), (SIMDATA, make_simdata(), 0x5555)])
    )
    (game / "Delta" / "EP01").mkdir(parents=True)
    (game / "Delta" / "EP01" / "SimulationDeltaBuild0.package").write_bytes(
        make_dbpf_v2([(SIMDATA, b"", 0x216AE), (SIMDATA, b"", 0x5555)], COMPRESS_DELETED)
    )
    (game / "Data" / "Client").mkdir()
    (game / "Data" / "Client" / "Strings_ENG_US.package").write_bytes(
        make_dbpf_v2([(STBL, make_stbl([(0xABCD, "Cheerful"), (0x1234, "Unused")]))])
    )
    vi = tmp_path / "vi.package"
    vi.write_bytes(make_dbpf_v2([(STBL, make_stbl([(0xABCD, "Vui Vẻ")]))]))
    out = tmp_path / "names.json"
    messages: list[str] = []

    assert build_names(game, [vi], out, messages.append) == out
    names = GameNames.load(out)
    assert names is not None
    entry = names.entry(0x216AE)
    assert entry is not None
    assert (entry["kind"], entry["tuning"], entry["en"]) == ("trait", "trait_Cheerful", "Cheerful")
    assert names.name(0x216AE) == "Vui Vẻ"
    assert names.entry(0x5555) is None  # removed by the delta package
    assert "Unused" not in out.read_text(encoding="utf-8")  # only strings the index needs
    assert messages[-2:] == ["English strings: 1/1", "Translated strings: 1/1"]


def test_pack_copy_wins_over_the_base_game(tmp_path: Path) -> None:
    base = make_dbpf_v2([(SIMDATA, make_simdata(), 0x216AE)])
    pack = make_simdata().replace(b"trait_Cheerful", b"trait_FromPack")
    for folder, name, data in (
        ("Data/Simulation", "SimulationFullBuild0", base),
        ("Data/Simulation", "SimulationDeltaBuild0", base),  # read again, still under the pack
        ("EP01", "SimulationFullBuild0", make_dbpf_v2([(SIMDATA, pack, 0x216AE)])),
    ):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / f"{name}.package").write_bytes(data)

    names = GameNames.load(build_names(tmp_path, out=tmp_path / "names.json"))

    assert names is not None
    entry = names.entry(0x216AE)
    assert entry is not None and entry["tuning"] == "trait_FromPack"


def test_build_names_needs_simulation_packages(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_names(tmp_path, out=tmp_path / "names.json")
