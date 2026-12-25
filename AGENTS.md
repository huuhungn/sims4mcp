# sims4mcp — AGENTS.md

## Stack

Python 3.11+ project. Package manager: pip / hatchling.

Key dependencies: `click` (CLI), `protobuf` (save data), `mcp>=2.3` (MCP server).

Entrypoints:
- `sims4mcp` CLI — `src/sims4mcp/cli.py` via `pyproject.toml` `[project.scripts]`
- MCP server — `src/sims4mcp/mcp_server.py` run via `python -m sims4mcp.mcp_server` (stdio)
- Library API — `from sims4mcp import load_save, SaveFile, Sim, ...`

## Dev commands

```sh
pip install -e . --group dev        # editable install plus test tools (pip 25.1+)
pytest -v                            # run all tests (no config needed)
pytest tests/ -k "dbpf or cli"     # run a focused subset
python -m sims4mcp info <save>     # CLI usage
python -m sims4mcp.mcp_server       # start MCP server over stdio
ruff check .                        # lint
ruff format --check .               # format
mypy src                            # types (strict)
```

CI (`.github/workflows/ci.yml`) runs those last three and `pytest` on Linux and Windows.

No test save files needed in repo — synthetic DBPF fixtures are in `tests/conftest.py`.

## Architecture

```
src/sims4mcp/
  __init__.py   — public API re-exports
  __main__.py   — `python -m sims4mcp` entry
  models.py     — dataclass models (Sim, Household, …)
  parser.py     — DBPF v2 container reader + save file parsing
  simdata.py    — SimData (binary tuning) reader
  gamedata.py   — builds and loads the name index (tuning id -> name)
  report.py     — text for one Sim, shared by the CLI and the MCP server
  cli.py        — click-based CLI (info, sims, households, build-names)
  mcp_server.py — MCP server wrapping the same parser API
  protos/       — generated protobuf modules (scripts/gen_protos.py); do not edit
```

Save file parsing chain:
1. `DBPFReader` — low-level container: reads header, parses index, decompresses zlib and RefPack resources
2. `SaveFileParser` — reads the one `SaveGameData` protobuf (type 0x0000000D) that holds every household and Sim
3. `load_save()` — convenience function, returns `SaveFile`

## Conventions

- Prefer dataclasses over pydantic models for parsed save data (simpler serialization)
- CLI uses click, not argparse
- MCP tools mirror CLI commands for consistency
- MCP tools raise `ToolError` for expected failures: the SDK hides every other exception from the model
- Type hints required everywhere; `from __future__ import annotations` in every module
- Line length 100, target Python 3.11+

## Save file info

Standard location: `~/Documents/Electronic Arts/The Sims 4/saves/`

Files are `.save` or `.save.ver{N}` (versioned backups). Format: DBPF v2.1 with zlib or RefPack resources (see README).

## Quirks / gotchas

- **No test save files in repo** — synthetic DBPF fixtures are in `tests/conftest.py`
- Sim ids are 64-bit: MCP clients may round them as JSON numbers, so tools take and print them as text
- Tests must not read the name index built on this machine; the autouse fixture in `tests/conftest.py` sees to it
