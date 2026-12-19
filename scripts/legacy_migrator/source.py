"""Читачі джерела старого складу (SQL-дамп pg_dump, дельта-скрипти та опційно PostgreSQL)."""

from __future__ import annotations

import gzip
import io
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, TextIO, Tuple, Union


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
        "remark, status, currency, address, client_name, project_number, agreement_number "
        "FROM out_tovars ORDER BY id",
    ),
]


# Точний порядок і типи колонок зі схеми pg_dump старого складу (sklad_2026-12-03.sql)
_STAGING_SCHEMA: Dict[str, List[Tuple[str, str]]] = {
    "tovar_groups": [
        ("id", "INTEGER PRIMARY KEY"),
        ("name", "TEXT"),
        ("parent_id", "INTEGER"),
        ("lft", "INTEGER"),
        ("rgt", "INTEGER"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "tovar_templates": [
        ("id", "INTEGER PRIMARY KEY"),
        ("name", "TEXT"),
        ("code", "TEXT"),
        ("tovar_group_id", "INTEGER"),
        ("input_type", "INTEGER"),
        ("unit", "INTEGER"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "suppliers": [
        ("id", "INTEGER PRIMARY KEY"),
        ("name", "TEXT"),
        ("address", "TEXT"),
        ("phones", "TEXT"),
        ("remark", "TEXT"),
        ("ownership", "TEXT"),
        ("email", "TEXT"),
        ("contact_person", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "responsible_people": [
        ("id", "INTEGER PRIMARY KEY"),
        ("first_name", "TEXT"),
        ("last_name", "TEXT"),
        ("email", "TEXT"),
        ("phones", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "users": [
        ("id", "INTEGER PRIMARY KEY"),
        ("login", "TEXT"),
        ("password", "TEXT"),
        ("f_name", "TEXT"),
        ("name", "TEXT"),
        ("email", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "warehouses": [
        ("id", "INTEGER PRIMARY KEY"),
        ("name", "TEXT"),
        ("user_id", "INTEGER"),
        ("main", "INTEGER"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "tech_fields": [
        ("id", "INTEGER PRIMARY KEY"),
        ("name", "TEXT"),
        ("address", "TEXT"),
        ("user_id", "INTEGER"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "tovars": [
        ("id", "INTEGER PRIMARY KEY"),
        ("date", "TEXT"),
        ("serial_number", "TEXT"),
        ("price", "REAL"),
        ("count", "REAL"),
        ("currency", "INTEGER"),
        ("supplier_id", "INTEGER"),
        ("user_id", "INTEGER"),
        ("tovar_template_id", "INTEGER"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("warranty_expire_date", "TEXT"),
        ("remark", "TEXT"),
        ("status", "INTEGER"),
    ],
    "warehouse_tovars": [
        ("id", "INTEGER PRIMARY KEY"),
        ("date", "TEXT"),
        ("tovar_id", "INTEGER"),
        ("warehouse_id", "INTEGER"),
        ("count", "REAL"),
        ("status", "INTEGER"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("remark", "TEXT"),
    ],
    "tech_field_tovars": [
        ("id", "INTEGER PRIMARY KEY"),
        ("tech_field_id", "INTEGER"),
        ("tovar_id", "INTEGER"),
        ("status", "INTEGER"),
        ("count", "REAL"),
        ("date", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("user_id", "INTEGER"),
        ("remark", "TEXT"),
        ("responsible_person_id", "INTEGER"),
    ],
    "out_tovars": [
        ("id", "INTEGER PRIMARY KEY"),
        ("date", "TEXT"),
        ("warehouse_id", "INTEGER"),
        ("tovar_id", "INTEGER"),
        ("count", "REAL"),
        ("user_id", "INTEGER"),
        ("price", "REAL"),
        ("_name", "TEXT"),
        ("f_name", "TEXT"),
        ("remark", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("status", "INTEGER"),
        ("currency", "INTEGER"),
        ("address", "TEXT"),
        ("client_name", "TEXT"),
        ("project_number", "TEXT"),
        ("agreement_number", "TEXT"),
    ],
}

_STAGING_TABLES = frozenset(_STAGING_SCHEMA.keys())


class PgSourceReader:
    """Читає стару БД напряму з PostgreSQL у транзакції REPEATABLE READ READ ONLY."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def read(self) -> LegacySnapshot:
        try:
            import psycopg2
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Пакет psycopg2 не встановлено; використовуйте --sql-dump або встановіть "
                "psycopg2-binary окремо для прямого підключення до PostgreSQL."
            ) from exc

        conn = psycopg2.connect(self.dsn)
        try:
            conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
            data: Dict[str, List[Dict[str, Any]]] = {}
            with conn.cursor() as cur:
                for table_name, query in _TABLES_SPEC:
                    cur.execute(query)
                    cols = [desc[0] for desc in cur.description]
                    data[table_name] = [dict(zip(cols, row)) for row in cur.fetchall()]
        finally:
            conn.close()
        return LegacySnapshot(**data)


_PG_UNESCAPE = {
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
}

_INT_COLS = frozenset(
    {
        "id",
        "parent_id",
        "lft",
        "rgt",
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
)
_FLOAT_COLS = frozenset({"price", "count"})


def _decode_pg_copy_field(raw: str) -> Optional[str]:
    if raw == r"\N":
        return None
    if "\\" not in raw:
        return raw
    out: List[str] = []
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


def _cast_value(val: Any, col_name: str, table_name: str) -> Any:
    if val is None:
        return None
    if col_name in _INT_COLS:
        if val == "":
            return None
        return int(val)
    if col_name in _FLOAT_COLS:
        if val == "":
            return None
        return float(val)
    if col_name == "main" and table_name == "warehouses":
        if isinstance(val, str):
            return val.strip().lower() in ("t", "true", "1")
        return bool(val)
    return val


def _strip_leading_sql_comments(sql: str) -> str:
    """Прибирає початкові пробіли та SQL-коментарі (-- і /* */)."""
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            nl = sql.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        break
    return sql[i:]


def _decode_pg_e_string(content: str) -> str:
    """Декодує вміст PostgreSQL E'...' (включно з \\n, \\t, \\', \\\\, '' і \\xHH)."""
    out: List[str] = []
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch == "'" and i + 1 < n and content[i + 1] == "'":
            out.append("'")
            i += 2
            continue
        if ch == "\\" and i + 1 < n:
            nxt = content[i + 1]
            if nxt in _PG_UNESCAPE:
                out.append(_PG_UNESCAPE[nxt])
                i += 2
                continue
            if nxt == "x" and i + 3 < n:
                hex_part = content[i + 2 : i + 4]
                if all(c in "0123456789abcdefABCDEF" for c in hex_part):
                    out.append(chr(int(hex_part, 16)))
                    i += 4
                    continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _rewrite_pg_dml_fragment_outside_quotes(fragment: str) -> str:
    """Перетворює PG-специфічний синтаксис поза рядками у сумісний із SQLite."""
    # public."tbl" або public.tbl -> "tbl"
    fragment = re.sub(r'\bpublic\."?(\w+)"?', r'"\1"', fragment, flags=re.IGNORECASE)
    # UPDATE ONLY "tbl" / DELETE FROM ONLY "tbl" -> UPDATE "tbl" / DELETE FROM "tbl"
    fragment = re.sub(r"\b(UPDATE|FROM)\s+ONLY\s+", r"\1 ", fragment, flags=re.IGNORECASE)
    # PG type casts: ::character varying(255), ::timestamp without time zone, ::integer[], ::text
    fragment = re.sub(
        r"::\s*(?:character\s+varying|timestamp(?:\s+with(?:out)?\s+time\s+zone)?|"
        r"time(?:\s+with(?:out)?\s+time\s+zone)?|double\s+precision|\w+)"
        r"(?:\s*\([^)]*\))?(?:\s*\[\s*\])*",
        "",
        fragment,
        flags=re.IGNORECASE,
    )
    # TRUE / FALSE -> 1 / 0
    fragment = re.sub(r"\bTRUE\b", "1", fragment, flags=re.IGNORECASE)
    fragment = re.sub(r"\bFALSE\b", "0", fragment, flags=re.IGNORECASE)
    return fragment


def _normalize_pg_dml_for_sqlite(stmt: str) -> str:
    """Нормалізує PostgreSQL DML (E'...', ::type, public., TRUE/FALSE) для SQLite."""
    out: List[str] = []
    plain_start = 0
    i = 0
    n = len(stmt)

    while i < n:
        ch = stmt[i]
        # Початок E'...' або e'...'
        if (
            ch in ("e", "E")
            and i + 1 < n
            and stmt[i + 1] == "'"
            and (i == 0 or not (stmt[i - 1].isalnum() or stmt[i - 1] == "_"))
        ):
            out.append(_rewrite_pg_dml_fragment_outside_quotes(stmt[plain_start:i]))
            j = i + 2
            while j < n:
                if stmt[j] == "\\":
                    j += 2
                    continue
                if stmt[j] == "'":
                    if j + 1 < n and stmt[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            raw_inner = stmt[i + 2 : j]
            decoded = _decode_pg_e_string(raw_inner)
            out.append("'" + decoded.replace("'", "''") + "'")
            i = j + 1 if j < n else n
            plain_start = i
            continue

        # Звичайний SQL-рядок '...'
        if ch == "'":
            out.append(_rewrite_pg_dml_fragment_outside_quotes(stmt[plain_start:i]))
            j = i + 1
            while j < n:
                if stmt[j] == "'":
                    if j + 1 < n and stmt[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            end = j + 1 if j < n else n
            out.append(stmt[i:end])
            i = end
            plain_start = i
            continue

        # Ідентифікатор у подвійних лапках "..."
        if ch == '"':
            out.append(_rewrite_pg_dml_fragment_outside_quotes(stmt[plain_start:i]))
            j = i + 1
            while j < n:
                if stmt[j] == '"':
                    if j + 1 < n and stmt[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            end = j + 1 if j < n else n
            out.append(stmt[i:end])
            i = end
            plain_start = i
            continue

        i += 1

    if plain_start < n:
        out.append(_rewrite_pg_dml_fragment_outside_quotes(stmt[plain_start:]))
    return "".join(out)


def _match_dollar_tag(text: str, pos: int) -> Optional[str]:
    m = re.match(r"\$(?:[A-Za-z_]\w*)?\$", text[pos:])
    return m.group(0) if m else None


class _StagingSqlProcessor:
    """Потоково завантажує COPY та DML із одного або кількох SQL-дампів у :memory: SQLite."""

    _COPY_RE = re.compile(
        r'^COPY\s+(?:public\.)?"?(\w+)"?\s*(?:\(([^)]+)\)\s*)?FROM\s+stdin;$',
        re.IGNORECASE,
    )
    _DML_TABLE_RE = re.compile(
        r'^(INSERT\s+INTO|UPDATE(?:\s+ONLY)?|DELETE\s+FROM(?:\s+ONLY)?)\s+(?:public\.)?"?(\w+)"?',
        re.IGNORECASE,
    )
    _TRUNCATE_RE = re.compile(
        r"^TRUNCATE(?:\s+TABLE)?(?:\s+ONLY)?\s+(.+)$",
        re.IGNORECASE | re.DOTALL,
    )

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def process_stream(self, stream: Iterable[str]) -> None:
        in_copy_table: Optional[str] = None
        copy_cols: List[str] = []
        copy_insert_sql: str = ""
        copy_batch: List[Tuple[Any, ...]] = []
        ignore_copy = False

        stmt_chunks: List[str] = []
        in_single_quote = False
        in_e_quote = False
        in_double_quote = False
        in_block_comment = False
        dollar_tag: Optional[str] = None

        def flush_copy_batch() -> None:
            if copy_batch and copy_insert_sql:
                self.conn.executemany(copy_insert_sql, copy_batch)
                copy_batch.clear()

        for line in stream:
            if in_copy_table is not None:
                stripped_line = line.rstrip("\r\n")
                if stripped_line == r"\.":
                    flush_copy_batch()
                    in_copy_table = None
                    copy_cols = []
                    copy_insert_sql = ""
                    ignore_copy = False
                    continue
                if ignore_copy:
                    continue
                raw_fields = stripped_line.split("\t")
                row_vals = tuple(
                    _cast_value(_decode_pg_copy_field(raw), col, in_copy_table)
                    for col, raw in zip(copy_cols, raw_fields)
                )
                copy_batch.append(row_vals)
                if len(copy_batch) >= 2000:
                    flush_copy_batch()
                continue

            # Перевіряємо однорядковий заголовок COPY лише у нейтральному стані парсера
            if (
                not in_single_quote
                and not in_e_quote
                and not in_double_quote
                and not in_block_comment
                and dollar_tag is None
            ):
                pending = _strip_leading_sql_comments("".join(stmt_chunks))
                if not pending:
                    candidate = line.strip()
                    m = self._COPY_RE.match(candidate)
                    if m:
                        stmt_chunks.clear()
                        tbl_name = m.group(1)
                        cols_raw = m.group(2)
                        in_copy_table = tbl_name
                        if tbl_name not in _STAGING_TABLES:
                            ignore_copy = True
                            continue
                        ignore_copy = False
                        if cols_raw:
                            copy_cols = [c.strip().strip('"') for c in cols_raw.split(",")]
                        else:
                            copy_cols = [c for c, _ in _STAGING_SCHEMA[tbl_name]]
                        placeholders = ", ".join("?" for _ in copy_cols)
                        cols_quoted = ", ".join(f'"{c}"' for c in copy_cols)
                        copy_insert_sql = (
                            f'INSERT OR REPLACE INTO "{tbl_name}" ({cols_quoted}) '
                            f"VALUES ({placeholders})"
                        )
                        continue

            # Посимвольний сканер рядка з урахуванням лапок, коментарів та ';'
            i = 0
            n = len(line)
            chunk_start = 0
            while i < n:
                ch = line[i]
                if in_block_comment:
                    if ch == "*" and i + 1 < n and line[i + 1] == "/":
                        in_block_comment = False
                        i += 2
                        continue
                    i += 1
                    continue

                if dollar_tag is not None:
                    if line.startswith(dollar_tag, i):
                        i += len(dollar_tag)
                        dollar_tag = None
                        continue
                    i += 1
                    continue

                if in_single_quote:
                    if in_e_quote and ch == "\\":
                        i += 2
                        continue
                    if ch == "'":
                        if i + 1 < n and line[i + 1] == "'":
                            i += 2
                            continue
                        in_single_quote = False
                        in_e_quote = False
                    i += 1
                    continue

                if in_double_quote:
                    if ch == '"':
                        if i + 1 < n and line[i + 1] == '"':
                            i += 2
                            continue
                        in_double_quote = False
                    i += 1
                    continue

                # Нейтральний стан
                if ch == "-" and i + 1 < n and line[i + 1] == "-":
                    # Коментар до кінця рядка
                    break
                if ch == "/" and i + 1 < n and line[i + 1] == "*":
                    in_block_comment = True
                    i += 2
                    continue
                if ch in ("e", "E") and i + 1 < n and line[i + 1] == "'":
                    prev_ch = line[i - 1] if i > 0 else ""
                    if not (prev_ch.isalnum() or prev_ch == "_"):
                        in_single_quote = True
                        in_e_quote = True
                        i += 2
                        continue
                if ch == "'":
                    in_single_quote = True
                    in_e_quote = False
                    i += 1
                    continue
                if ch == '"':
                    in_double_quote = True
                    i += 1
                    continue
                if ch == "$":
                    tag = _match_dollar_tag(line, i)
                    if tag is not None:
                        dollar_tag = tag
                        i += len(tag)
                        continue
                if ch == ";":
                    stmt_chunks.append(line[chunk_start:i])
                    raw_stmt = "".join(stmt_chunks)
                    stmt_chunks.clear()
                    self._execute_statement_if_relevant(raw_stmt)
                    i += 1
                    chunk_start = i
                    continue
                i += 1

            if chunk_start < n:
                stmt_chunks.append(line[chunk_start:])

        if stmt_chunks:
            tail = "".join(stmt_chunks).strip()
            if tail:
                self._execute_statement_if_relevant(tail)

    def _execute_statement_if_relevant(self, raw_stmt: str) -> None:
        cleaned = _strip_leading_sql_comments(raw_stmt).strip()
        if not cleaned:
            return

        trunc_m = self._TRUNCATE_RE.match(cleaned)
        if trunc_m:
            rest = trunc_m.group(1)
            # Відсікаємо RESTART IDENTITY / CONTINUE IDENTITY / CASCADE / RESTRICT
            rest = re.sub(
                r"\b(?:RESTART\s+IDENTITY|CONTINUE\s+IDENTITY|CASCADE|RESTRICT)\b.*$",
                "",
                rest,
                flags=re.IGNORECASE,
            ).strip()
            for part in rest.split(","):
                tbl = re.sub(r'^public\.', "", part.strip(), flags=re.IGNORECASE).strip('" ')
                if tbl in _STAGING_TABLES:
                    self.conn.execute(f'DELETE FROM "{tbl}"')
            return

        dml_m = self._DML_TABLE_RE.match(cleaned)
        if not dml_m:
            return
        tbl_name = dml_m.group(2)
        if tbl_name not in _STAGING_TABLES:
            return

        sqlite_sql = _normalize_pg_dml_for_sqlite(cleaned)
        self.conn.execute(sqlite_sql)


class SqlDumpSourceReader:
    """Автономне читання текстового pg_dump (.sql / .sql.gz / '-' stdin) та дельта-скриптів."""

    def __init__(
        self,
        sql_paths: Union[Path, str, Sequence[Union[Path, str]]],
        *,
        stdin_stream: Optional[TextIO] = None,
        allow_empty: bool = False,
    ) -> None:
        if isinstance(sql_paths, (Path, str)):
            raw_list: Sequence[Union[Path, str]] = [sql_paths]
        else:
            raw_list = list(sql_paths)
        if not raw_list:
            raise ValueError("Не вказано жодного SQL-файлу для читання.")
        self.sql_paths: List[Union[Path, str]] = [
            "-" if str(p) == "-" else Path(p) for p in raw_list
        ]
        self.stdin_stream = stdin_stream
        self.allow_empty = allow_empty

    def _open_input(self, source: Union[Path, str]) -> Tuple[TextIO, bool]:
        if isinstance(source, str) and source == "-":
            if self.stdin_stream is not None:
                return self.stdin_stream, False
            return io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace"), False
        path = Path(source)
        if not path.exists():
            raise FileNotFoundError(f"SQL-дамп не знайдено: {path}")
        if path.suffix.lower() == ".gz":
            return gzip.open(path, "rt", encoding="utf-8", errors="replace"), True
        return path.open("rt", encoding="utf-8", errors="replace"), True

    def read(self) -> LegacySnapshot:
        conn = sqlite3.connect(":memory:")
        try:
            for tbl_name, cols in _STAGING_SCHEMA.items():
                cols_sql = ", ".join(f'"{c}" {ctype}' for c, ctype in cols)
                conn.execute(f'CREATE TABLE "{tbl_name}" ({cols_sql})')

            processor = _StagingSqlProcessor(conn)
            for src in self.sql_paths:
                stream, should_close = self._open_input(src)
                try:
                    with conn:
                        processor.process_stream(stream)
                finally:
                    if should_close:
                        stream.close()

            rows: Dict[str, List[Dict[str, Any]]] = {}
            for tbl_name, query in _TABLES_SPEC:
                cur = conn.execute(query)
                col_names = [desc[0] for desc in cur.description]
                rows[tbl_name] = [
                    {
                        col: _cast_value(val, col, tbl_name)
                        for col, val in zip(col_names, raw_row)
                    }
                    for raw_row in cur.fetchall()
                ]
        finally:
            conn.close()

        if not self.allow_empty and not rows["tovar_templates"] and not rows["tovars"]:
            sources_str = ", ".join(str(p) for p in self.sql_paths)
            raise ValueError(
                f"У переданому SQL-дампі не знайдено даних таблиць tovar_templates/tovars ({sources_str})."
            )

        return LegacySnapshot(**rows)
