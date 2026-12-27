# sims4mcp

CLI and MCP adapter for inspecting The Sims 4 save files.  
Parse `.save` files to extract Sims, households, traits, careers, and more.

## Quick start

```sh
pip install -e .
```

List info from your latest save (auto-detected from `~/Documents/Electronic Arts/The Sims 4/saves/`):

```sh
sims4mcp info
```

Or target a specific file:

```sh
sims4mcp info ~/Documents/Electronic\ Arts/The\ Sims\ 4/saves/slot_00000002.save
sims4mcp sims ~/Documents/Electronic\ Arts/The\ Sims\ 4/saves/slot_00000002.save
sims4mcp sims --sim-id 123456 path/to/save.save
sims4mcp sims --name "Bella Goth" path/to/save.save
sims4mcp households path/to/save.save
```

`SIMS4MCP_SAVE_DIR` overrides the default save folder (for example a network share).

## Names

Saves store tuning ids. Build a name index once from the game folder (read only), optionally
with translated string packages, such as the Vietnamese package of the Sims 4 Translation Hub:

```sh
sims4mcp build-names "C:/Program Files/EA Games/The Sims 4" path/to/translation.package
```

Run it on the PC that has the game (seconds) and copy the index over: reading the packages through a
slow network share can take hours. Build it again after a game patch.

It reads each pack's SimData tuning (traits, likes, Lovestruck turn-ons and turn-offs, careers and
level titles, skills and their level costs, buffs, moods, relationship bits) and string tables, and writes
`%LOCALAPPDATA%/sims4mcp/names.json` (`~/.cache/sims4mcp/names.json` elsewhere,
`SIMS4MCP_NAMES` to override). The index holds names and string keys only, no game files. Rebuild it after updating sims4mcp so
new kinds of names (such as turn-ons) are picked up.
When it exists, `sims` and the MCP server show names in the translated language, then English,
then the tuning name, and hide what the game hides (non-personality traits, hidden buffs,
invisible relationship bits).

## MCP server

```sh
python -m sims4mcp.mcp_server   # stdio; needs mcp>=2.3
```

Exposes tools: `list_households`, `list_sims`, `get_sim`, `load_save`. They read the most recently
written save, and read it again when the game saves; `load_save` with a path (or a file name in the
save folder) stays on that file until `load_save` is called without one. When a new save cannot be read yet, they
answer from the copy read before and say so. Example client config:

```json
{"mcpServers": {"sims4mcp": {"command": "path/to/.venv/Scripts/python.exe",
  "args": ["-m", "sims4mcp.mcp_server"], "env": {"SIMS4MCP_SAVE_DIR": "path/to/saves"}}}}
```

## Tests

```sh
pip install -e . --group dev   # pip 25.1+
pytest -v   # synthetic fixtures; set SIMS4MCP_REAL_SAVE=<path to a .save> to also parse a real save
ruff check . && ruff format --check . && mypy src
```

## Save format

A `.save` is a DBPF v2.1 package. One resource of type `0x0000000D` holds the whole
`SaveGameData` protobuf message (households, Sims, zones); the rest are thumbnails and
per-zone data. Resources use zlib or the game's internal RefPack compression, both handled
in `parser.py`. The protobuf modules in `src/sims4mcp/protos` are compiled from
[Llama Logic](https://github.com/Llama-Logic/LlamaLogic)'s `.proto` files (MIT); regenerate
them with `scripts/gen_protos.py`.

## Caveats

- **Relationships** come from the save slot's relationship service (friendship and romance
  tracks, -100..100) plus visible relationship bits.
- **Moodlets** are the buffs re-applied from saved commodities; buffs that come back from traits
  or the environment after loading are not in the save.
- **Current save over a network share** — the game can create a save in `%TEMP%` and move it into
  `saves`, so the file keeps the permissions of `%TEMP%` and a share account may be refused. On the
  game PC, `icacls "<saves folder>\Slot_*.save" /reset` gives it back the permissions of the folder;
  each new save needs it again. Until then the MCP tools answer from the copy read before or the
  newest older save they can read, and say so; the `sims4mcp` command stops with an error.
- **Read-only** — no write support. You can inspect but not modify saves.
- **Format shifts** — a game patch can add protobuf fields; unknown fields are skipped.

## Stack

Python 3.11+, click (CLI), protobuf (save data), mcp (MCP SDK), pydantic (models).
