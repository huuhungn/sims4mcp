"""MCP server exposing a Sims 4 save: households, Sims and their details."""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

from sims4mcp.models import SaveFile
from sims4mcp.parser import find_saves, load_save
from sims4mcp.report import sim_lines

server = MCPServer("sims4mcp")
_current_save: SaveFile | None = None


def _get_save() -> SaveFile:
    global _current_save
    if _current_save is None:
        saves = find_saves()
        if not saves:
            raise RuntimeError("No save files found (set SIMS4MCP_SAVE_DIR or call load_save)")
        _current_save = load_save(saves[-1])
    return _current_save


@server.tool(name="load_save")
def load_save_tool(path: str = "") -> str:
    """Load a save file by path, or the most recently written save when no path is given."""
    global _current_save
    if path:
        sf = load_save(Path(path))
    else:
        saves = find_saves()
        if not saves:
            return "No save files found"
        sf = load_save(saves[-1])
    _current_save = sf
    return f"Loaded: {sf.name} ({sf.slot_name}), {len(sf.sims)} Sims"


@server.tool()
def list_households() -> str:
    """List all households in the current save with their funds and Sims."""
    lines = []
    for hh in _get_save().households:
        sims_list = ", ".join(f"{s.first_name} {s.last_name}" for s in hh.sims)
        funds = f" §{hh.funds.simoleons:,.0f}" if hh.funds else ""
        player = " (player)" if hh.is_player else ""
        lines.append(f"  {hh.name}{funds}{player} — {sims_list}")
    return "\n".join(lines) or "(none)"


@server.tool()
def list_sims(household_name: str = "") -> str:
    """List all Sims, optionally only those of households whose name contains household_name."""
    filter_hh = household_name.strip().lower()
    lines = []
    for hh in _get_save().households:
        if filter_hh and filter_hh not in hh.name.lower():
            continue
        for sim in hh.sims:
            age = f" ({sim.age.value})" if sim.age else ""
            lines.append(f"  [{sim.id}] {sim.first_name} {sim.last_name}{age} — {hh.name}")
    return "\n".join(lines) or "(none)"


@server.tool()
def get_sim(sim_id: int | None = None, sim_name: str = "") -> str:
    """Details of a Sim by id or name: traits, likes, career, skills, moodlets, relationships."""
    name = sim_name.strip().lower()
    lines: list[str] = []
    for hh in _get_save().households:
        for sim in hh.sims:
            full = f"{sim.first_name} {sim.last_name}".lower()
            if (sim_id is not None and sim.id == sim_id) or (name and name in full):
                lines += sim_lines(sim, hh.name)
                lines.append("")
    return "\n".join(lines) or "Sim not found"


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
