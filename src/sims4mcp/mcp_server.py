"""MCP server exposing a Sims 4 save: households, Sims and their details."""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from sims4mcp.models import Household, SaveFile, Sim
from sims4mcp.parser import default_save_dir, find_saves, load_save
from sims4mcp.report import sim_lines

MAX_DETAILED_SIMS = 5  # above this, get_sim lists the matches instead of describing each

server = MCPServer("sims4mcp")
_current_save: SaveFile | None = None
_loaded_at: tuple[int, int] | None = None  # the loaded file's (mtime_ns, size)
_follow_newest = True  # no path was asked for: move on when the game writes a newer save


def _open(path: Path) -> SaveFile:
    global _current_save, _loaded_at
    try:
        stat = path.stat()
        # The SDK shows the model only ToolError messages; anything else reads as a bare failure.
        save = load_save(path)
    except FileNotFoundError:
        names = ", ".join(p.name for p in reversed(find_saves(path.parent)))
        there = f"Saves in {path.parent}: {names}" if names else f"No saves in {path.parent}"
        raise ToolError(f"No such save file: {path}. {there}") from None
    except OSError as exc:
        raise ToolError(
            f"Cannot read {path}: {exc.strerror or exc}. If the game has this save open, "
            "copy the file and load the copy."
        ) from exc
    except ValueError as exc:
        raise ToolError(f"{path} is not a readable Sims 4 save: {exc}") from exc
    _current_save, _loaded_at = save, (stat.st_mtime_ns, stat.st_size)
    return save


def _newest() -> Path:
    saves = find_saves()
    if not saves:
        raise ToolError(
            f"No save files in {default_save_dir()}. Call load_save with the full path of a "
            ".save file, or set SIMS4MCP_SAVE_DIR to the folder that holds the saves."
        )
    return saves[-1]


def _get_save() -> SaveFile:
    """The current save, read again when the file changed (or a newer one appeared)."""
    path = _newest() if _follow_newest or _current_save is None else _current_save.path
    if _current_save is not None and _current_save.path == path:
        try:
            stat = path.stat()
        except OSError:
            return _current_save  # deleted or unreachable: keep answering from what was read
        if _loaded_at == (stat.st_mtime_ns, stat.st_size):
            return _current_save
    return _open(path)


@server.tool(name="load_save")
def load_save_tool(path: str = "") -> str:
    """Choose the save the other tools read, and report its name and number of Sims.

    path: full path of a .save file (or a .save.ver0 backup), or just its file name inside the
    default save folder. Leave it empty for the most recently written save. The other tools load
    that newest save by themselves, so call this only to pick another one.
    """
    global _follow_newest
    if path.strip():
        target = Path(path.strip()).expanduser()
        if not target.is_absolute() and not target.exists():
            target = default_save_dir() / target
        save = _open(target)
        _follow_newest = False
    else:
        save = _open(_newest())
        _follow_newest = True
    return f"Loaded: {save.name} ({save.slot_name}), {len(save.sims)} Sims"


@server.tool()
def list_households() -> str:
    """List every household in the current save: name, funds and Sims.

    Played households are marked (player); the one being played in this save is marked (active).
    """
    save = _get_save()
    lines = []
    for hh in save.households:
        sims_list = ", ".join(f"{s.first_name} {s.last_name}" for s in hh.sims)
        funds = f" §{hh.funds.simoleons:,.0f}" if hh.funds else ""
        player = " (player)" if hh.is_player else ""
        active = " (active)" if hh.id == save.active_household_id else ""
        lines.append(f"  {hh.name}{funds}{player}{active} — {sims_list}")
    return "\n".join(lines) or "The save has no households."


def _brief(sim: Sim, household: Household) -> str:
    age = f" ({sim.age.value})" if sim.age else ""
    return f"  [{sim.id}] {sim.first_name} {sim.last_name}{age} — {household.name}"


@server.tool()
def list_sims(household_name: str = "") -> str:
    """List Sims as "[id] name (age) — household"; pass an id to get_sim for the details.

    household_name: part of a household's name, any case. Leave it empty for every Sim in the
    save, which can be hundreds of lines.
    """
    wanted = household_name.strip().lower()
    households = [hh for hh in _get_save().households if wanted in hh.name.lower()]
    if wanted and not households:
        raise ToolError(
            f"No household name contains {household_name.strip()!r}. "
            "Call list_households for the names."
        )
    return "\n".join(_brief(s, hh) for hh in households for s in hh.sims) or "No Sims found."


@server.tool()
def get_sim(sim_id: str | int = "", sim_name: str = "") -> str:
    """Describe a Sim: age, mood, traits, likes, career, skills, moodlets, relationships.

    Give one of the two. sim_id: the id from list_sims, as a string (ids are too long for a JSON
    number in many clients). sim_name: part of the full name, any case; when it matches more than
    a few Sims, they are listed with their ids instead.
    """
    wanted, name = str(sim_id).strip(), sim_name.strip().lower()
    if not wanted and not name:
        raise ToolError("Give sim_id (from list_sims) or sim_name.")
    matches = [
        (sim, hh)
        for hh in _get_save().households
        for sim in hh.sims
        if (wanted and str(sim.id) == wanted)
        or (name and name in f"{sim.first_name} {sim.last_name}".lower())
    ]
    if not matches:
        asked = f"id {wanted}" if wanted else f"a name containing {sim_name.strip()!r}"
        raise ToolError(f"No Sim with {asked}. Call list_sims for names and ids.")
    if len(matches) > MAX_DETAILED_SIMS:
        listed = "\n".join(_brief(sim, hh) for sim, hh in matches)
        return f"{len(matches)} Sims match; call get_sim with one id:\n{listed}"
    return "\n\n".join("\n".join(sim_lines(sim, hh.name)) for sim, hh in matches)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
