"""Читачі джерела старого складу (PostgreSQL у READ ONLY та SQL-дамп pg_dump)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List


@dataclass
class LegacySnapshot:
    """Повний зліпок потрібних таблиць старого складу в пам'яті."""

    tovar_groups: List[Dict[str, Any]]
    tovar_templates: List[Dict[str, Any]]
    suppliers: List[Dict[str, Any]]
    responsible_people: List[Dict[str, Any]]
    users: List[Dict[str, Any]]
    warehouses: List[Dict[str, Any]]
    tech_fields: List[Dict[str, Any]]
    tovars: List[Dict[str, Any]]
    warehouse_tovars: List[Dict[str, Any]]
    tech_field_tovars: List[Dict[str, Any]]
    out_tovars: List[Dict[str, Any]]


_TABLES_SPEC: List[tuple[str, str]] = [
    ("tovar_groups", "SELECT id, name, parent_id FROM tovar_groups ORDER BY id"),
    (
        "tovar_templates",
        "SELECT id, name, code, tovar_group_id, input_type, unit FROM tovar_templates ORDER BY id",
    ),
    (
        "suppliers",
        "SELECT id, name, address, phones, remark, email, contact_person FROM suppliers ORDER BY id",
    ),
    (
        "responsible_people",
        "SELECT id, first_name, last_name, email, phones FROM responsible_people ORDER BY id",
    ),
    ("users", "SELECT id, login, f_name, name, email FROM users ORDER BY id"),
    ("warehouses", "SELECT id, name, user_id, main FROM warehouses ORDER BY id"),
    ("tech_fields", "SELECT id, name, address, user_id FROM tech_fields ORDER BY id"),
    (
        "tovars",
        "SELECT id, date, serial_number, price, count, currency, supplier_id, user_id, "
        "tovar_template_id, remark, status FROM tovars ORDER BY id",
    ),
    (
        "warehouse_tovars",
        "SELECT id, date, tovar_id, warehouse_id, count, status, remark "
        "FROM warehouse_tovars ORDER BY id",
    ),
    (
        "tech_field_tovars",
        "SELECT id, tech_field_id, tovar_id, status, count, date, user_id, remark, "
        "responsible_person_id FROM tech_field_tovars ORDER BY id",
    ),
    (
        "out_tovars",
        "SELECT id, date, warehouse_id, tovar_id, count, user_id, price, _name, f_name, "
        "remark, status, currency, address, client_name, agreement_number "
        "FROM out_tovars ORDER BY id",
    ),
]


class PgSourceReader:
    """Читає стару БД напряму з PostgreSQL у транзакції REPEATABLE READ READ ONLY."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def read(self) -> LegacySnapshot:
        import psycopg2

        conn = psycopg2.connect(self.dsn)
        try:
            conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
            data: Dict[str, List[Dict[str, Any]]] = {}
            with conn.cursor() as cur:
                for name, query in _TABLES_SPEC:
                    cur.execute(query)
                    cols = [desc[0] for desc in cur.description]
                    data[name] = [dict(zip(cols, row)) for row in cur.fetchall()]
            conn.rollback()
            return LegacySnapshot(**data)
        finally:
            conn.close()


_PG_UNESCAPE = {
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
}


def _decode_pg_copy_field(raw: str):
    if raw == r"\N":
        return None
    if "\\" not in raw:
        return raw
    out = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in _PG_UNESCAPE:
                out.append(_PG_UNESCAPE[nxt])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _cast_value(val, col_name: str, table_name: str):
    if val is None:
        return None
    int_cols = {
        "id",
        "parent_id",
        "tovar_group_id",
        "input_type",
        "unit",
        "user_id",
        "currency",
        "supplier_id",
        "tovar_template_id",
        "status",
        "tovar_id",
        "warehouse_id",
        "tech_field_id",
        "responsible_person_id",
    }
    float_cols = {"price", "count"}
    if col_name in int_cols:
        return int(val)
    if col_name in float_cols:
        return float(val)
    if col_name == "main" and table_name == "warehouses":
        return val in ("t", "true", "1", True)
    return val


class SqlDumpSourceReader:
    """Автономне читання текстового pg_dump (секції `COPY ... FROM stdin;`)."""

    _COPY_RE = re.compile(r'^(?:COPY\s+)(?:public\.)?"?(\w+)"?\s*\(([^)]+)\)\s+FROM\s+stdin;$')

    def __init__(self, sql_path: Path) -> None:
        self.sql_path = Path(sql_path)

    def read(self) -> LegacySnapshot:
        needed = {name for name, _ in _TABLES_SPEC}
        tables: Dict[str, List[Dict[str, Any]]] = {name: [] for name in needed}

        lines = self.sql_path.read_text(encoding="utf-8", errors="replace").splitlines()
        i = 0
        total = len(lines)
        while i < total:
            m = self._COPY_RE.match(lines[i])
            if not m:
                i += 1
                continue
            tbl = m.group(1)
            cols = [c.strip().strip('"') for c in m.group(2).split(",")]
            i += 1
            if tbl not in needed:
                while i < total and lines[i] != r"\.":
                    i += 1
                i += 1
                continue
            rows = tables[tbl]
            while i < total and lines[i] != r"\.":
                raw_fields = lines[i].split("\t")
                row = {}
                for col, raw_val in zip(cols, raw_fields):
                    row[col] = _cast_value(_decode_pg_copy_field(raw_val), col, tbl)
                rows.append(row)
                i += 1
            i += 1

        for rows in tables.values():
            rows.sort(key=lambda r: r.get("id") or 0)
        return LegacySnapshot(**tables)
