from __future__ import annotations

from pathlib import Path

from sims4mcp import mcp_server


def test_tools_on_minimal_save(minimal_save: Path) -> None:
    assert mcp_server.load_save_tool(str(minimal_save)).startswith("Loaded: test_save (Test Slot)")
    assert "Test Family" in mcp_server.list_households()
    assert "Jane Doe" in mcp_server.list_sims("test")
    assert "[1001] Jane Doe" in mcp_server.get_sim(sim_name="jane")
    assert "Jane Doe" in mcp_server.get_sim(sim_id=1001)
    assert mcp_server.get_sim(sim_name="nobody") == "Sim not found"


def test_tools_are_registered() -> None:
    names = {t.name for t in mcp_server.server._tool_manager.list_tools()}
    assert names == {"load_save", "list_households", "list_sims", "get_sim"}
