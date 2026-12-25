"""Reader for SimData ('DATA') resources, the game's binary form of tuning.

A SimData blob has tables of rows; a table with a schema has named, typed columns, a table without
one is a plain array (what vector cells point into). Every offset is relative to the field holding
it, and 0x80000000 means null.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

NULL_OFFSET = -0x80000000

# Column data types
T_BOOL, T_INT32, T_UINT32, T_INT64, T_UINT64, T_FLOAT = 0, 6, 7, 8, 9, 10
T_OBJECT, T_VECTOR, T_TABLE_REF, T_LOC_KEY = 13, 14, 18, 20
SCALAR_FORMATS = {
    T_BOOL: "<?",
    1: "<b",
    2: "<b",
    3: "<B",
    4: "<h",
    5: "<H",
    T_INT32: "<i",
    T_UINT32: "<I",
    T_INT64: "<q",
    T_UINT64: "<Q",
    T_FLOAT: "<f",
    T_TABLE_REF: "<Q",
    T_LOC_KEY: "<I",
}


@dataclass
class Table:
    name: str
    schema: str
    data_type: int
    row_size: int
    row_pos: int | None
    row_count: int
    columns: list[tuple[str, int, int]] = field(default_factory=list)  # name, type, offset


class SimData:
    def __init__(self, data: bytes) -> None:
        if data[:4] != b"DATA":
            raise ValueError("Not a SimData resource")
        self.data = data
        self.tables = self._read_tables()

    def _rel(self, pos: int) -> int | None:
        (v,) = struct.unpack_from("<i", self.data, pos)
        return None if v == NULL_OFFSET else pos + v

    def _cstr(self, pos: int | None) -> str:
        if pos is None:
            return ""
        end = self.data.find(b"\0", pos)
        return self.data[pos:end].decode("utf-8", "replace")

    def _read_tables(self) -> list[Table]:
        b = self.data
        table_pos = self._rel(8)
        (table_count,) = struct.unpack_from("<i", b, 12)
        schema_pos = self._rel(16)
        (schema_count,) = struct.unpack_from("<i", b, 20)
        schemas: dict[int, tuple[str, list[tuple[str, int, int]]]] = {}
        for i in range(schema_count if schema_pos is not None else 0):
            p = schema_pos + i * 24  # type: ignore[operator]
            col_pos = self._rel(p + 16)
            (col_count,) = struct.unpack_from("<I", b, p + 20)
            cols = []
            for j in range(col_count if col_pos is not None else 0):
                c = col_pos + j * 20  # type: ignore[operator]
                (ctype,) = struct.unpack_from("<H", b, c + 8)
                (coff,) = struct.unpack_from("<I", b, c + 12)
                cols.append((self._cstr(self._rel(c)), ctype, coff))
            schemas[p] = (self._cstr(self._rel(p)), cols)
        tables = []
        for i in range(table_count if table_pos is not None else 0):
            p = table_pos + i * 28  # type: ignore[operator]
            spos = self._rel(p + 8)
            dtype, row_size = struct.unpack_from("<II", b, p + 12)
            (row_count,) = struct.unpack_from("<I", b, p + 24)
            schema, cols = schemas.get(spos, ("", [])) if spos is not None else ("", [])
            tables.append(
                Table(
                    self._cstr(self._rel(p)),
                    schema,
                    dtype,
                    row_size,
                    self._rel(p + 20),
                    row_count,
                    cols,
                )
            )
        return tables

    def row(self, table: Table, index: int = 0) -> dict[str, Any]:
        """Decode one row: scalars as values, vectors as (position, count), objects as position."""
        if table.row_pos is None or index >= table.row_count:
            return {}
        base = table.row_pos + index * table.row_size
        out: dict[str, Any] = {}
        for name, ctype, off in table.columns:
            fmt = SCALAR_FORMATS.get(ctype)
            if fmt:
                (out[name],) = struct.unpack_from(fmt, self.data, base + off)
            elif ctype == T_VECTOR:
                (count,) = struct.unpack_from("<I", self.data, base + off + 4)
                out[name] = (self._rel(base + off), count)
            elif ctype == T_OBJECT:
                out[name] = self._rel(base + off)
        return out

    def vector(self, ref: tuple[int | None, int]) -> list[Any]:
        """Return the elements of a vector cell: scalars, or row dicts for object elements."""
        pos, count = ref
        if pos is None or count == 0:
            return []
        table = self._table_at(pos)
        if table is None:
            return []
        first = (pos - table.row_pos) // table.row_size  # type: ignore[operator]
        if table.columns:
            return [self.row(table, first + i) for i in range(count)]
        fmt = SCALAR_FORMATS.get(table.data_type)
        if fmt is None:
            return []
        return [
            struct.unpack_from(fmt, self.data, pos + i * table.row_size)[0] for i in range(count)
        ]

    def _table_at(self, pos: int) -> Table | None:
        for t in self.tables:
            if t.row_pos is not None and t.row_pos <= pos < t.row_pos + t.row_size * t.row_count:
                return t
        return None
