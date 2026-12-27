"""MCP server exposing a Sims 4 save: households, Sims and their details."""

from __future__ import annotations

import threading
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
_lock = threading.Lock()  # the SDK runs tools in threads; the three values above change together


def _stamp(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def _open(path: Path) -> SaveFile:
    """Read *path* and make it the current save. The SDK shows the model ToolError messages only."""
    global _current_save, _loaded_at
    try:
        if path.is_dir():  # up to Python 3.13 this raises when a network share is gone
            raise ToolError(f"{path} is a folder; give the path of a .save file.")
        stamp = _stamp(path)  # before reading: a change meanwhile is noticed on the next call
        save = load_save(path)
    except FileNotFoundError:
        names = ", ".join(p.name for p in reversed(find_saves(path.parent)))
        there = f"Saves in {path.parent}: {names}" if names else f"No saves in {path.parent}"
        raise ToolError(f"No such save file: {path}. {there}") from None
    except OSError as exc:
        raise ToolError(
            f"Cannot read {path}: {exc.strerror or exc}. This account may lack "
            "permission, or another program has it open: copy the file on its own PC and load that."
        ) from exc
    except ValueError as exc:
        raise ToolError(f"{path} is not a readable Sims 4 save: {exc}") from exc
    if not save.households:
        raise ToolError(f"{path} holds no households; the game may still be writing it.")
    _current_save, _loaded_at = save, stamp
    return save


def _open_newest(reread: bool = False) -> tuple[SaveFile, str]:
    """The newest save that can be read, and a note when a newer one could not.

    The game gives a slot's current .save its own permissions, so over a network share often only
    the backups (.save.ver0) can be read.
    """
    error: ToolError | None = None
    slot = ""
    for path in reversed(find_saves()):
        try:
            current = _current_save
            if reread or current is None or current.path != path or not _is_unchanged(path):
                if current and error and _follow_newest and _stamp(path) < (_loaded_at or (0, 0)):
                    break  # the copy in memory is newer than this file
                current = _open(path)
        except (ToolError, OSError) as exc:
            if error is None:
                error, slot = ToolError(str(exc)), path.name.split(".")[0]
            continue
        if error is None:
            return current, ""
        other = "" if path.name.split(".")[0] == slot else ", which is another save slot"
        return current, f"Note: answering from the older {path.name}{other}. {error}\n"
    raise error or ToolError(
        f"No save files in {default_save_dir()}. Call load_save with the full path of a "
        ".save file, or set SIMS4MCP_SAVE_DIR to the folder that holds the saves."
    )


def _is_unchanged(path: Path) -> bool:
    try:
        return _stamp(path) == _loaded_at
    except OSError:
        return False  # _open reports why


def _get_save() -> tuple[SaveFile, str]:
    """The current save, read again when the file changed or a newer one appeared, and a note.

    When nothing can be read any more, the copy read earlier still answers and the note says so;
    the note is empty when the save asked for was read.
    """
    with _lock:
        current = _current_save
        try:
            if _follow_newest or current is None:
                return _open_newest()
            return (current if _is_unchanged(current.path) else _open(current.path)), ""
        except ToolError as exc:
            if current is None:
                raise
            return current, f"Note: answering from {current.path.name} as read earlier. {exc}\n"


@server.tool(name="load_save")
def load_save_tool(path: str = "") -> str:
    """Choose the save the other tools read, and report its file, slot name and number of Sims.

    path: full path of a .save file (or a .save.ver0 backup), or just its file name inside the
    default save folder. Leave it empty for the most recently written save. The other tools load
    that newest save by themselves, so call this only to pick another one.
    """
    global _follow_newest
    note = ""
    with _lock:
        if path.strip():
            save = _open(default_save_dir() / path.strip())  # an absolute path replaces the folder
            _follow_newest = False
        else:
            save, note = _open_newest(reread=True)  # the name index may be new
            _follow_newest = True
    return f"{note}Loaded: {save.name} ({save.slot_name}), {len(save.sims)} Sims, from {save.path}"


@server.tool()
def list_households() -> str:
    """List every household in the current save: name, funds and Sims.

    Played households are marked (player); the one being played in this save is marked (active).
    """
    save, note = _get_save()
    lines = []
    for hh in save.households:
        sims_list = ", ".join(s.full_name for s in hh.sims)
        funds = f" §{hh.funds.simoleons:,.0f}" if hh.funds else ""
        player = " (player)" if hh.is_player else ""
        active = " (active)" if hh.id == save.active_household_id else ""
        lines.append(f"  {hh.name}{funds}{player}{active} — {sims_list}")
    return note + "\n".join(lines)


def _brief(sim: Sim, household: Household) -> str:
    age = f" ({sim.age.value})" if sim.age else ""
    return f"  [{sim.id}] {sim.full_name}{age} — {household.name}"


@server.tool()
def list_sims(household_name: str = "") -> str:
    """List Sims as "[id] name (age) — household"; pass an id to get_sim for the details.

    household_name: part of a household's name, any case. Leave it empty for the Sims of all
    households, which can be hundreds of lines.
    """
    wanted = household_name.strip().lower()
    save, note = _get_save()
    households = [hh for hh in save.households if wanted in hh.name.lower()]
    if wanted and not households:
        raise ToolError(
            f"{note}No household name contains {household_name.strip()!r}. "
            "Call list_households for the names."
        )
    lines = [_brief(sim, hh) for hh in households for sim in hh.sims]
    return note + ("\n".join(lines) or "No Sims found.")


@server.tool()
def get_sim(sim_id: str | int | None = None, sim_name: str = "") -> str:
    """Describe a Sim: age, mood, traits, likes, career, skills, moodlets, relationships.

    Give one of the two; sim_id wins. sim_id: the id from list_sims, as a string (ids are too long
    for a JSON number in many clients). sim_name: part of the full name, any case; when it matches
    more than a few Sims, they are listed with their ids instead.
    """
    wanted, name = str(sim_id if sim_id is not None else "").strip(), sim_name.strip().lower()
    if not wanted and not name:
        raise ToolError("Give sim_id (from list_sims) or sim_name.")

    def matches_query(sim: Sim) -> bool:
        if wanted:
            return str(sim.id) == wanted
        return name in sim.full_name.lower()

    save, note = _get_save()
    matches = [(sim, hh) for hh in save.households for sim in hh.sims if matches_query(sim)]
    if not matches:
        asked = f"id {wanted}" if wanted else f"a name containing {sim_name.strip()!r}"
        raise ToolError(f"{note}No Sim with {asked}. Call list_sims for names and ids.")
    if len(matches) > MAX_DETAILED_SIMS:
        listed = "\n".join(_brief(sim, hh) for sim, hh in matches)
        return f"{note}{len(matches)} Sims match; call get_sim with one id:\n{listed}"
    return note + "\n\n".join("\n".join(sim_lines(sim, hh.name)) for sim, hh in matches)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
