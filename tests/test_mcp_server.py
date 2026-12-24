from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from conftest import make_dbpf_v2, make_save_game_data
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from sims4mcp import mcp_server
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


@pytest.mark.parametrize("content", [b"", b"not a save", make_dbpf_v2([(0xD, b"\xff" * 40)])])
def test_a_damaged_file_is_reported(tmp_path: Path, content: bytes) -> None:
    bad = tmp_path / "bad.save"
    bad.write_bytes(content)
    assert "not a readable Sims 4 save" in error("load_save", {"path": str(bad)})


def test_a_failed_load_keeps_the_current_save(tmp_path: Path) -> None:
    write_save(tmp_path / "a.save", "A", 1000)
    write_save(tmp_path / "b.save", "B", 2000)
    mcp_server.load_save_tool("a.save")
    error("load_save", {"path": "c.save"})
    assert mcp_server._get_save().slot_name == "A"


def test_the_newest_save_is_followed_until_one_is_chosen(tmp_path: Path) -> None:
    a = write_save(tmp_path / "a.save", "A", 1000)
    assert mcp_server._get_save().slot_name == "A"
    assert mcp_server._get_save() is mcp_server._get_save()  # unchanged file: not parsed again
    write_save(a, "A again", 1500)
    assert mcp_server._get_save().slot_name == "A again"
    write_save(tmp_path / "b.save", "B", 2000)
    assert mcp_server._get_save().slot_name == "B"
    mcp_server.load_save_tool("a.save")  # a bare name is looked up in the save folder
    assert mcp_server._get_save().slot_name == "A again"
    write_save(a, "A changed", 1600)
    assert mcp_server._get_save().slot_name == "A changed"
    a.unlink()
    assert mcp_server._get_save().slot_name == "A changed"
    assert "(B)" in mcp_server.load_save_tool()


def test_many_matches_are_listed_with_ids_only(tmp_path: Path) -> None:
    write_save(tmp_path / "a.save", "A", 1000, sims=6)
    out = mcp_server.get_sim(sim_name="clone")
    assert out.startswith("6 Sims match")
    assert "[433154325468840003] Clone" in out
    assert "Household:" not in out
    # As a JSON number this id would reach the server rounded; the schema takes a string.
    one = mcp_server.get_sim(sim_id="433154325468840003")
    assert one.startswith("[433154325468840003]") and "Household: Roe" in one
