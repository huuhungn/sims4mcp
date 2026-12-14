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
sims4mcp households path/to/save.save
```

## MCP server

```sh
mcp run src/sims4mcp/mcp_server.py
```

Exposes tools: `list_households`, `list_sims`, `get_sim`, `load_save`.

## Tests

```sh
pytest -v   # synthetic fixtures; set SIMS4MCP_REAL_SAVE=<path to a .save> to also parse a real save
```

## Save format

A `.save` is a DBPF v2.1 package. One resource of type `0x0000000D` holds the whole
`SaveGameData` protobuf message (households, Sims, zones); the rest are thumbnails and
per-zone data. Resources use zlib or the game's internal RefPack compression, both handled
in `parser.py`. The protobuf modules in `src/sims4mcp/protos` are compiled from
[Llama Logic](https://github.com/Llama-Logic/LlamaLogic)'s `.proto` files (MIT); regenerate
them with `scripts/gen_protos.py`.

## Caveats

- **Ids, not names** — traits and careers are tuning instance ids (hex). Names need the
  game's tuning and string tables.
- **Not parsed yet** — skills (stored as points, levels need the skill curves), moodlets and
  relationships are in the message but not mapped to the models.
- **Read-only** — no write support. You can inspect but not modify saves.
- **Format shifts** — a game patch can add protobuf fields; unknown fields are skipped.

## Stack

Python 3.11+, click (CLI), protobuf (save data), mcp (MCP SDK), pydantic (models).
