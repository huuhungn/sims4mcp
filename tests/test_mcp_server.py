from __future__ import annotations

import asyncio
import os
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import pytest
from conftest import COMPRESS_ZLIB, make_dbpf_v2, make_save_game_data
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from sims4mcp import mcp_server
from sims4mcp.models import SaveFile
from sims4mcp.protos import FileSerialization_pb2


@pytest.fixture(autouse=True)
def _fresh_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_server, "_current_save", None)
    monkeypatch.setattr(mcp_server, "_loaded_at", None)
    monkeypatch.setattr(mcp_server, "_follow_newest", True)
    monkeypatch.setenv("SIMS4MCP_SAVE_DIR", str(tmp_path))


def write_save(path: Path, slot: str, mtime: int, sims: int = 0) -> Path:
    """The minimal save with another slot name and *sims* extra Sims called Clone."""
    sgd = FileSerialization_pb2.SaveGameData()
    sgd.ParseFromString(make_save_game_data())
    sgd.save_slot.slot_name = slot
    for i in range(sims):
        sgd.sims.add(sim_id=433154325468840000 + i, household_id=2, first_name="Clone", age=32)
    path.write_bytes(make_dbpf_v2([(0xD, sgd.SerializeToString())]))
    os.utime(path, (mtime, mtime))
    return path


def slot() -> str:
    return mcp_server._get_save()[0].slot_name


def call(tool: str, args: dict[str, object]) -> str:
    """Call a tool as a client does, through its input schema."""
    result = asyncio.run(mcp_server.server.call_tool(tool, args))
    return str(result)


def error(tool: str, args: dict[str, object]) -> str:
    """The message the model gets when a call fails; a crash would hide it."""
    with pytest.raises(ToolError) as info:
        asyncio.run(mcp_server.server.call_tool(tool, args))
    assert not isinstance(info.value, UnexpectedToolError)
    return str(info.value)


def test_tools_on_minimal_save(minimal_save: Path) -> None:
    assert mcp_server.load_save_tool(str(minimal_save)).startswith("Loaded: test_save (Test Slot)")
    assert "Test Family §20,000 (player) (active) — Jane Doe" in mcp_server.list_households()
    assert "Jane Doe" in mcp_server.list_sims("test")
    assert "Bob" not in mcp_server.list_sims("test")
    assert "[1001] Jane Doe" in mcp_server.get_sim(sim_name="jane")
    assert "Jane Doe" in mcp_server.get_sim(sim_id=1001)
    assert "Jane Doe" in mcp_server.get_sim(sim_id="1001")


def test_tools_are_registered() -> None:
    names = {t.name for t in mcp_server.server._tool_manager.list_tools()}
    assert names == {"load_save", "list_households", "list_sims", "get_sim"}


def test_failures_tell_the_model_what_to_do(tmp_path: Path) -> None:
    assert "SIMS4MCP_SAVE_DIR" in error("list_sims", {})
    write_save(tmp_path / "a.save", "A", 1000)
    write_save(tmp_path / "b.save", "B", 2000)
    assert "b.save, a.save" in error("load_save", {"path": str(tmp_path / "c.save")})
    assert "list_households" in error("list_sims", {"household_name": "nope"})
    assert "list_sims" in error("get_sim", {"sim_name": "nobody"})
    assert "sim_id" in error("get_sim", {})
    assert "is a folder" in error("load_save", {"path": str(tmp_path)})


def _broken_zlib() -> bytes:
    data = bytearray(make_dbpf_v2([(0xD, make_save_game_data())], COMPRESS_ZLIB))
    data[96:100] = b"\xff" * 4  # the first resource starts right after the header
    return bytes(data)


@pytest.mark.parametrize(
    "content", [b"", b"not a save", make_dbpf_v2([(0xD, b"\xff" * 40)]), _broken_zlib()]
)
def test_a_damaged_file_is_reported(tmp_path: Path, content: bytes) -> None:
    bad = tmp_path / "bad.save"
    bad.write_bytes(content)
    assert "not a readable Sims 4 save" in error("load_save", {"path": str(bad)})


def test_a_save_without_content_is_not_taken_for_an_empty_one(tmp_path: Path) -> None:
    (tmp_path / "a.save").write_bytes(make_dbpf_v2([]))
    assert "holds no households" in error("list_households", {})


def test_a_locked_save_is_explained_and_the_earlier_copy_still_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_save(tmp_path / "a.save", "A", 1000)
    call("list_sims", {})
    write_save(tmp_path / "b.save", "B", 2000)

    def locked(_path: Path) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(mcp_server, "load_save", locked)
    assert "copy the file" in error("load_save", {"path": "b.save"})
    out = call("list_households", {})
    assert "Note: answering from the older a.save, which is another save slot. Cannot read" in out
    assert "Test Family" in out
    # A miss may be due to the old copy, so it carries the note as well.
    assert "Note: answering from the older a.save" in error("get_sim", {"sim_name": "clone"})
    assert "Note: answering from the older a.save" in error("list_sims", {"household_name": "nope"})


def test_the_newest_readable_save_answers_when_the_newest_is_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_save(tmp_path / "a.save.ver1", "Older", 1000)
    write_save(tmp_path / "a.save.ver0", "Backup", 2000)
    write_save(tmp_path / "a.save", "Current", 3000)
    real = mcp_server.load_save

    def locked(path: Path) -> SaveFile:
        if path.name == "a.save":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(mcp_server, "load_save", locked)
    out = call("load_save", {})
    assert "Note: answering from the older a.save.ver0. Cannot read" in out and "(Backup)" in out
    assert "older a.save.ver0" in call("list_sims", {})
    write_save(tmp_path / "a.save.ver0", "Next backup", 4000)  # the game saved again
    assert slot() == "Next backup"
    monkeypatch.setattr(mcp_server, "load_save", real)
    write_save(tmp_path / "a.save", "Current", 5000)
    assert slot() == "Current"
    assert "Note:" not in call("list_sims", {})


def test_older_files_are_tried_in_turn_and_another_slot_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_save(tmp_path / "b.save", "B", 500)
    write_save(tmp_path / "a.save.ver1", "Older", 1000)
    write_save(tmp_path / "a.save.ver0", "Backup", 2000).write_bytes(b"junk")
    os.utime(tmp_path / "a.save.ver0", (2000, 2000))
    (tmp_path / "a.save").write_bytes(b"junk")
    out = call("load_save", {})
    assert "older a.save.ver1. " in out and "a.save is not a readable" in out and "(Older)" in out
    (tmp_path / "a.save.ver1").unlink()
    monkeypatch.setattr(mcp_server, "_current_save", None)
    assert "older b.save, which is another save slot. " in call("list_sims", {})


def test_a_copy_in_memory_is_not_replaced_by_an_older_backup(tmp_path: Path) -> None:
    write_save(tmp_path / "a.save.ver0", "Backup", 2000)
    a = write_save(tmp_path / "a.save", "Current", 3000)
    assert slot() == "Current"
    a.write_bytes(b"half")  # the game is writing it again
    os.utime(a, (4000, 4000))
    assert "Note: answering from a.save as read earlier" in call("list_sims", {})
    assert slot() == "Current"


def test_load_save_reads_an_unchanged_save_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_save(tmp_path / "a.save", "A", 1000)
    call("load_save", {})
    before = mcp_server._current_save
    call("list_sims", {})
    assert mcp_server._current_save is before
    call("load_save", {})  # names from a new index are applied while reading
    assert mcp_server._current_save is not before


def test_a_lost_network_share_is_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_save(tmp_path / "a.save", "A", 1000)

    def gone(_path: Path) -> bool:  # what Python 3.11 to 3.13 does
        raise OSError(22, "The specified network name is no longer available")

    monkeypatch.setattr(Path, "is_dir", gone)
    assert "no longer available" in error("load_save", {"path": "a.save"})


def test_a_choice_wins_over_a_newest_save_being_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_save(tmp_path / "a.save", "A", 1000)
    write_save(tmp_path / "b.save", "B", 2000)
    reading_b, go_on = threading.Event(), threading.Event()
    real = mcp_server.load_save

    def slow(path: Path) -> SaveFile:
        if path.name == "b.save":
            reading_b.set()
            go_on.wait(5)
        return real(path)

    monkeypatch.setattr(mcp_server, "load_save", slow)
    with ThreadPoolExecutor(2) as pool:
        listing = pool.submit(mcp_server.list_households)
        assert reading_b.wait(5)
        choice = pool.submit(mcp_server.load_save_tool, "a.save")
        wait([choice], timeout=0.3)  # without the lock the choice finishes here and is then undone
        go_on.set()
        listing.result(5)
        assert "(A)" in choice.result(5)
    assert slot() == "A"


def test_a_failed_load_keeps_the_current_save(tmp_path: Path) -> None:
    write_save(tmp_path / "a.save", "A", 1000)
    write_save(tmp_path / "b.save", "B", 2000)
    mcp_server.load_save_tool("a.save")
    error("load_save", {"path": "c.save"})
    assert slot() == "A"


def test_the_newest_save_is_followed_until_one_is_chosen(tmp_path: Path) -> None:
    a = write_save(tmp_path / "a.save", "A", 1000)
    assert slot() == "A"
    assert mcp_server._get_save()[0] is mcp_server._get_save()[0]  # not parsed again
    write_save(a, "A again", 1500)
    assert slot() == "A again"
    write_save(tmp_path / "b.save", "B", 2000)
    assert slot() == "B"
    mcp_server.load_save_tool("a.save")  # a bare name is looked up in the save folder
    assert slot() == "A again"
    write_save(a, "A changed", 1600)
    assert slot() == "A changed"
    a.unlink()
    assert slot() == "A changed"
    assert "Note: answering from a.save as read earlier. No such save" in call("list_sims", {})
    assert "(B)" in mcp_server.load_save_tool()


def test_many_matches_are_listed_with_ids_only(tmp_path: Path) -> None:
    write_save(tmp_path / "a.save", "A", 1000, sims=6)
    out = mcp_server.get_sim(sim_name="clone")
    assert out.startswith("6 Sims match")
    assert "[433154325468840003] Clone" in out
    assert "Household:" not in out
    # As a JSON number this id would reach the server rounded; the schema takes a string.
    tools = asyncio.run(mcp_server.server.list_tools())
    schema = next(t for t in tools if t.name == "get_sim").input_schema
    assert {"type": "string"} in schema["properties"]["sim_id"]["anyOf"]
    one = call("get_sim", {"sim_id": "433154325468840003", "sim_name": "clone"})
    assert "[433154325468840003]" in one and "Household: Roe" in one and "match" not in one
    assert "Jane Doe" in call("get_sim", {"sim_id": None, "sim_name": "jane"})


def test_tools_name_a_sim_without_a_name(unnamed_save: Path) -> None:
    mcp_server.load_save_tool(str(unnamed_save))
    assert "Bob Roe, (unnamed), Doc" in mcp_server.list_households()
    assert "[1003] (unnamed) (adult)" in mcp_server.list_sims()
    assert mcp_server.get_sim(sim_name="unnamed").startswith("[1003] (unnamed)\n")
    assert "    (unnamed): +0 / +0" in mcp_server.get_sim(sim_id="1001")
