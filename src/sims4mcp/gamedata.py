"""Names for the tuning ids found in saves (traits, careers, skills, buffs, relationship bits).

`build_names` reads the game's SimData tuning and English string tables, plus optional translated
string packages (such as the Vietnamese package from the Sims 4 Translation Hub), and writes a JSON
index to the user cache. The index holds tuning names, string keys and texts only, no game files.
`GameNames.load` reads it back for the parser.
"""

from __future__ import annotations

import json
import os
import re
import struct
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from sims4mcp.parser import COMPRESS_DELETED, DBPFReader
from sims4mcp.simdata import SimData

SIMDATA = 0x545AC67A
STBL = 0x220557DA
PACK_DIR = re.compile(r"^(EP|GP|SP|FP)\d+$", re.IGNORECASE)

# SimData schema -> (kind, column holding the display name key)
KINDS = {
    "Trait": ("trait", "display_name"),
    "Preference": ("preference", "display_name"),
    "AttractionPreference": ("attraction_preference", "display_name"),  # Lovestruck turn-ons/offs
    "TunableCareerTrack": ("career_track", "career_name"),
    "CareerLevel": ("career_level", "title"),
    "Skill": ("skill", "stat_name"),
    "Commodity": ("commodity", "stat_name"),
    "Statistic": ("statistic", "stat_name"),
    "RelationshipBit": ("relationship_bit", "display_name"),
    "Aspiration": ("aspiration", "display_name"),
}
EXTRA_COLUMNS = (
    "trait_type",
    "cas_trait_hidden",
    "hidden",
    "visible",
    "skill_level_type",
    "mood_type",
)
MODULE_SKILL = "statistics.skill.Skill"
MODULE_RELATIONSHIP = "relationships.relationship_track.RelationshipTrack"


# Trait types shown in the Sim profile (game enum TraitType 0 = personality), checked on a save.
VISIBLE_TRAIT_TYPES = {0}


def tuning_hash(name: str) -> int:
    """FNV-1 64-bit hash of a lower-cased tuning name, as the game hashes generated tuning."""
    h = 0xCBF29CE484222325
    for byte in name.lower().encode("utf-8"):
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        h ^= byte
    return h


def default_names_path() -> Path:
    env = os.environ.get("SIMS4MCP_NAMES")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(base) / "sims4mcp" / "names.json"


def simulation_packages(game_dir: Path) -> list[Path]:
    """Tuning packages, base game first; within a pack the full build before its delta."""
    packs = sorted(p.name for p in game_dir.iterdir() if p.is_dir() and PACK_DIR.match(p.name))
    candidates = [
        game_dir / "Data" / "Simulation" / "SimulationFullBuild0.package",
        game_dir / "Data" / "Simulation" / "SimulationDeltaBuild0.package",
    ]
    for pack in packs:
        candidates += [
            game_dir / pack / "SimulationFullBuild0.package",
            game_dir / "Delta" / pack / "SimulationDeltaBuild0.package",
        ]
    return [p for p in candidates if p.is_file()]


def string_packages(game_dir: Path, locale: str = "ENG_US") -> list[Path]:
    dirs = [game_dir / "Data" / "Client"]
    for d in (game_dir, game_dir / "Delta"):
        if d.is_dir():
            dirs += [p for p in sorted(d.iterdir()) if p.is_dir() and PACK_DIR.match(p.name)]
    return [p for d in dirs if (p := d / f"Strings_{locale}.package").is_file()]


def stbl_entries(data: bytes) -> Iterable[tuple[int, str]]:
    """Yield (key, text) from an STBL v5 resource."""
    if data[:4] != b"STBL":
        return
    (count,) = struct.unpack_from("<Q", data, 7)
    pos = 21
    for _ in range(count):
        key, _flags, length = struct.unpack_from("<IBH", data, pos)
        pos += 7
        yield key, data[pos : pos + length].decode("utf-8", "replace")
        pos += length


def _read_strings(packages: Iterable[Path], wanted: set[int]) -> dict[int, str]:
    out: dict[int, str] = {}
    for path in packages:
        try:
            with DBPFReader(path) as reader:
                for entry in reader.entries(STBL):
                    for key, text in stbl_entries(reader.read(entry)):
                        if key in wanted and text:
                            out[key] = text
        except (ValueError, struct.error) as exc:
            raise ValueError(f"Cannot read {path}: {exc}") from exc
    return out


def _index_simdata(
    sd: SimData, instance: int, tuning: dict[str, Any], modules: dict[str, Any]
) -> None:
    if not sd.tables:
        return
    head = sd.tables[0]
    row = sd.row(head)
    if head.schema == MODULE_SKILL:
        for item in sd.vector(row["SKILL_LEVEL_LIST"]):
            modules.setdefault("skill_levels", {})[str(item["key"])] = sd.vector(item["value"])
        return
    if head.schema == MODULE_RELATIONSHIP:
        modules["friendship_track"] = row.get("FRIENDSHIP_TRACK")
        modules["romance_track"] = row.get("ROMANCE_TRACK")
        return
    if head.schema == "Mood":
        mood_keys = [k for k in sd.vector(row.get("mood_names", (None, 0))) if k]
        tuning[str(instance)] = {
            "kind": "mood",
            "tuning": head.name,
            "key": mood_keys[0] if mood_keys else 0,
        }
        return
    kind_col = KINDS.get(head.schema)
    if kind_col is None and "buff_name" in row:  # Buff and its subclasses (ClothingBuff, ...)
        kind_col = ("buff", "buff_name")
    if kind_col is None:
        return
    kind, col = kind_col
    entry: dict[str, Any] = {"kind": kind, "tuning": head.name, "key": row.get(col) or 0}
    for extra in EXTRA_COLUMNS:
        if extra in row:
            entry[extra] = row[extra]
    if kind == "career_track" and "career_levels" in row:
        entry["levels"] = sd.vector(row["career_levels"])
    tuning[str(instance)] = entry


def build_names(
    game_dir: Path,
    translations: Iterable[Path] = (),
    out: Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Build the name index from a game folder (read only) and write it as JSON."""
    say = progress or (lambda _m: None)
    packs: dict[str, dict[str, Any]] = {}  # "Simulation" (the base game), "EP01", ...
    modules: dict[str, Any] = {}
    packages = simulation_packages(game_dir)
    if not packages:
        raise FileNotFoundError(f"No Simulation*Build0.package under {game_dir}")
    for i, path in enumerate(packages, 1):
        t0 = time.time()
        skipped = 0
        pack = packs.setdefault(path.parent.name, {})
        with DBPFReader(path) as reader:
            for entry in reader.entries(SIMDATA):
                # A delta removes tuning from its own pack only: when a patch moves tuning to the
                # base game, the pack's delta deletes the old copy and the base delta adds the new.
                if entry.compression == COMPRESS_DELETED:
                    pack.pop(str(entry.instance_id), None)
                    continue
                try:
                    data = reader.read(entry)
                    if data[:4] == b"DATA":
                        _index_simdata(SimData(data), entry.instance_id, pack, modules)
                except (ValueError, struct.error, KeyError, IndexError):
                    skipped += 1  # one unreadable resource should not stop the whole build
        say(
            f"[{i}/{len(packages)}] {path.parent.name}/{path.name} {time.time() - t0:.0f}s"
            + (f", {skipped} skipped" if skipped else "")
        )
    tuning = {i: e for pack in packs.values() for i, e in pack.items()}
    keys = {e["key"] for e in tuning.values() if e["key"]}
    english = _read_strings(string_packages(game_dir), keys)
    say(f"English strings: {len(english)}/{len(keys)}")
    translated = _read_strings(translations, keys)
    say(f"Translated strings: {len(translated)}/{len(keys)}")
    for entry in tuning.values():
        key = entry["key"]
        if key in english:
            entry["en"] = english[key]
        if key in translated and translated[key] != english.get(key):
            entry["vi"] = translated[key]
    target = out or default_names_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "game_dir": str(game_dir),
        "built": time.strftime("%Y-%m-%d %H:%M"),
        "translations": [str(p) for p in translations],
        **modules,
        "tuning": tuning,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return target


class GameNames:
    """Lookups over a built name index."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.tuning: dict[str, dict[str, Any]] = payload.get("tuning", {})
        self.skill_levels: dict[str, list[int]] = payload.get("skill_levels", {})
        self.friendship_track: int | None = payload.get("friendship_track")
        self.romance_track: int | None = payload.get("romance_track")
        self._buff_by_hash: dict[int, int] | None = None

    @classmethod
    def load(cls, path: Path | None = None) -> GameNames | None:
        target = path or default_names_path()
        if not target.is_file():
            return None
        try:
            names = cls(json.loads(target.read_text(encoding="utf-8")))
            # Checked here: a wrong shape would otherwise fail only at the first lookup.
            if not isinstance(names.skill_levels, dict) or not all(
                isinstance(e, dict) and "kind" in e and isinstance(e.get("tuning"), str)
                for e in names.tuning.values()
            ):
                raise ValueError("unexpected layout")
            return names
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"sims4mcp: ignoring name index {target}: {exc}", file=sys.stderr)
            return None

    def entry(self, tuning_id: int) -> dict[str, Any] | None:
        return self.tuning.get(str(tuning_id))

    def name(self, tuning_id: int) -> str | None:
        """Translated name, else English, else the tuning name."""
        e = self.entry(tuning_id)
        if e is None:
            return None
        return e.get("vi") or e.get("en") or e.get("tuning")

    def has_text(self, tuning_id: int) -> bool:
        e = self.entry(tuning_id)
        return bool(e and (e.get("vi") or e.get("en")))

    def is_visible_bit(self, bit_id: int) -> bool:
        """Relationship bits the game shows: tuned visible and with a name."""
        e = self.entry(bit_id)
        return bool(e and e.get("visible", True) and (e.get("vi") or e.get("en")))

    def is_visible_trait(self, entry: dict[str, Any]) -> bool:
        """Traits the game shows in the Sim's profile: personality-type traits with a name."""
        return (
            entry["kind"] == "trait"
            and entry.get("trait_type", 0) in VISIBLE_TRAIT_TYPES
            and bool(entry.get("vi") or entry.get("en"))
        )

    def buff_for_commodity(self, commodity_id: int) -> int | None:
        """The buff whose temporary commodity has this id (the hash of the buff's tuning name)."""
        if self._buff_by_hash is None:
            self._buff_by_hash = {
                tuning_hash(e["tuning"]): int(i)
                for i, e in self.tuning.items()
                if e["kind"] == "buff"
            }
        return self._buff_by_hash.get(commodity_id)

    def skill_level(self, skill_id: int, points: float) -> int | None:
        """Skill level from points: level n needs the sum of the first n level costs."""
        e = self.entry(skill_id)
        if e is None or "skill_level_type" not in e:
            return None
        costs = self.skill_levels.get(str(e["skill_level_type"]))
        if not costs:
            return None
        level, total = 0, 0
        for cost in costs:
            total += cost
            if points < total:
                break
            level += 1
        return level


def _main(argv: list[str]) -> int:
    if len(argv) < 1:
        print("usage: python -m sims4mcp.gamedata <game dir> [translated .package ...]")
        return 2
    path = build_names(Path(argv[0]), [Path(p) for p in argv[1:]], progress=print)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
