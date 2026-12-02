"""Schema introspection and the two schema representations the system uses.

1. *Prompt representation* (`render_ddl`): compact CREATE TABLE text with PK/FK
   constraints, comments and a few sample values. This is what the LLM sees.
2. *Retrieval representation* (`table_document`, `column_documents`): natural
   language documents that are embedded. One document per table (name, purpose,
   column list, join partners) plus one per column (name, type, description,
   sample values), so a question that only mentions a value ("Texas") or one
   attribute ("refund") can still hit the right table through its column.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

import psycopg2

SAMPLE_TYPES = ("text", "character varying", "varchar", "char", "boolean")
MAX_INDEXED_VALUES = 200


@dataclass
class Column:
    name: str
    type: str
    nullable: bool = True
    comment: str | None = None
    samples: list[str] = field(default_factory=list)   # shown in the prompt (categorical columns, <= 25 values)
    is_pk: bool = False
    values: list[str] = field(default_factory=list)    # value index for retrieval (<= 200 distinct text values)


@dataclass
class ForeignKey:
    table: str
    column: str
    ref_table: str
    ref_column: str


@dataclass
class Table:
    name: str
    columns: list[Column]
    comment: str | None = None
    foreign_keys: list[ForeignKey] = field(default_factory=list)


@dataclass
class Schema:
    tables: dict[str, Table]

    @property
    def foreign_keys(self) -> list[ForeignKey]:
        return [fk for t in self.tables.values() for fk in t.foreign_keys]

    def neighbors(self, table: str) -> set[str]:
        out = set()
        for fk in self.foreign_keys:
            if fk.table == table:
                out.add(fk.ref_table)
            elif fk.ref_table == table:
                out.add(fk.table)
        out.discard(table)
        return out

    def subset(self, names) -> "Schema":
        return Schema({n: self.tables[n] for n in self.tables if n in set(names)})

    def merged(self, other: "Schema") -> "Schema":
        return Schema({**self.tables, **other.tables})

    def as_sqlglot_mapping(self) -> dict[str, dict[str, str]]:
        return {t.name: {c.name: c.type for c in t.columns} for t in self.tables.values()}


# ---------------------------------------------------------------- introspection
def introspect(db, schema_name: str | None = None, with_samples: bool = True) -> Schema:
    if db.dialect == "sqlite":
        return _introspect_sqlite(db.connect(), with_samples)
    if schema_name is None:
        from sda.config import settings
        schema_name = settings.db_schema
    return _introspect_postgres(db.connect(), schema_name, with_samples)


def _introspect_postgres(conn, schema_name: str, with_samples: bool) -> Schema:
    cur = conn.cursor()
    try:
        cur.execute("""
            SELECT c.table_name, c.column_name, c.data_type, c.is_nullable = 'YES',
                   col_description(format('%%I.%%I', c.table_schema, c.table_name)::regclass, c.ordinal_position),
                   obj_description(format('%%I.%%I', c.table_schema, c.table_name)::regclass, 'pg_class')
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON t.table_schema = c.table_schema AND t.table_name = c.table_name AND t.table_type = 'BASE TABLE'
            WHERE c.table_schema = %s
            ORDER BY c.table_name, c.ordinal_position""", (schema_name,))
        tables: dict[str, Table] = {}
        for tname, cname, ctype, nullable, ccomment, tcomment in cur.fetchall():
            t = tables.setdefault(tname, Table(tname, [], tcomment))
            t.columns.append(Column(cname, ctype, nullable, ccomment))

        cur.execute("""
            SELECT kcu.table_name, kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
            WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s""", (schema_name,))
        pks = set(cur.fetchall())
        for t in tables.values():
            for c in t.columns:
                c.is_pk = (t.name, c.name) in pks

        cur.execute("""
            SELECT cl.relname, a.attname, rcl.relname, ra.attname
            FROM pg_constraint con
            JOIN pg_class cl ON cl.oid = con.conrelid
            JOIN pg_namespace ns ON ns.oid = cl.relnamespace
            JOIN pg_class rcl ON rcl.oid = con.confrelid
            JOIN LATERAL unnest(con.conkey, con.confkey) AS k(col, rcol) ON TRUE
            JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.col
            JOIN pg_attribute ra ON ra.attrelid = con.confrelid AND ra.attnum = k.rcol
            WHERE con.contype = 'f' AND ns.nspname = %s""", (schema_name,))
        for tname, col, rtable, rcol in cur.fetchall():
            if tname in tables:
                tables[tname].foreign_keys.append(ForeignKey(tname, col, rtable, rcol))

        if with_samples:
            for t in tables.values():
                for c in t.columns:
                    if c.type in SAMPLE_TYPES and not c.is_pk:
                        cur.execute(f'SELECT COUNT(DISTINCT "{c.name}") FROM "{t.name}"')
                        n = cur.fetchone()[0]
                        if 0 < n <= MAX_INDEXED_VALUES:
                            cur.execute(f'SELECT DISTINCT "{c.name}" FROM "{t.name}" '
                                        f'WHERE "{c.name}" IS NOT NULL ORDER BY 1 LIMIT {MAX_INDEXED_VALUES}')
                            c.values = [str(r[0]) for r in cur.fetchall()]
                            if n <= 25:  # categorical column: values are useful for value linking
                                c.samples = c.values[:25]
    finally:
        conn.rollback()
        cur.close()
    return Schema(tables)


def _introspect_sqlite(conn: sqlite3.Connection, with_samples: bool = True) -> Schema:
    tables: dict[str, Table] = {}
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for name in names:
        cols = [Column(r[1], (r[2] or "text").lower(), not r[3], None, [], bool(r[5]))
                for r in conn.execute(f'PRAGMA table_info("{name}")')]
        t = Table(name, cols)
        for r in conn.execute(f'PRAGMA foreign_key_list("{name}")'):
            ref_col = r[4]
            if ref_col is None:  # FK to the referenced table's PK
                pk = [c[1] for c in conn.execute(f'PRAGMA table_info("{r[2]}")') if c[5]]
                ref_col = pk[0] if pk else r[3]
            t.foreign_keys.append(ForeignKey(name, r[3], r[2], ref_col))
        tables[name] = t
    # Spider FKs sometimes use different capitalisation than the table names
    lower = {n.lower(): n for n in tables}
    for t in tables.values():
        for fk in t.foreign_keys:
            fk.ref_table = lower.get(fk.ref_table.lower(), fk.ref_table)
    if with_samples:
        for t in tables.values():
            for c in t.columns:
                numeric = ("int", "real", "float", "double", "numeric", "decimal", "number", "date", "time", "bool")
                if c.is_pk or any(k in c.type for k in numeric):
                    continue  # only text-like (or untyped) columns; non-string values are dropped below
                try:
                    vals = [r[0] for r in conn.execute(
                        f'SELECT DISTINCT "{c.name}" FROM "{t.name}" WHERE "{c.name}" IS NOT NULL '
                        f'LIMIT {MAX_INDEXED_VALUES + 1}')]
                except sqlite3.Error:
                    continue
                vals = [str(v) for v in vals if isinstance(v, str)]
                if 0 < len(vals) <= MAX_INDEXED_VALUES:
                    c.values = sorted(vals)
                    if len(vals) <= 25 and all(len(v) <= 60 for v in vals):
                        c.samples = c.values
    return Schema(tables)


# ---------------------------------------------------------------- rendering
def render_ddl(schema: Schema, with_comments: bool = True, with_samples: bool = True) -> str:
    """Compact DDL for the LLM prompt."""
    blocks = []
    for t in schema.tables.values():
        lines = []
        if with_comments and t.comment:
            lines.append(f"-- {t.comment}")
        lines.append(f"CREATE TABLE {t.name} (")
        parts = []
        for c in t.columns:
            s = f"  {c.name} {c.type}" + (" PRIMARY KEY" if c.is_pk else "")
            notes = []
            if with_comments and c.comment:
                notes.append(c.comment)
            if with_samples and c.samples:
                notes.append("values: " + ", ".join(c.samples))
            parts.append((s, notes))
        for fk in t.foreign_keys:
            parts.append((f"  FOREIGN KEY ({fk.column}) REFERENCES {fk.ref_table}({fk.ref_column})", []))
        for i, (s, notes) in enumerate(parts):
            sep = "," if i < len(parts) - 1 else ""
            lines.append(s + sep + (f"  -- {'; '.join(notes)}" if notes else ""))
        lines.append(");")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def humanize(name: str) -> str:
    return re.sub(r"[_\W]+", " ", name).strip()


def table_document(t: Table, schema: Schema, with_comments: bool = True) -> str:
    parts = [f"Table {t.name} ({humanize(t.name)})."]
    if with_comments and t.comment:
        parts.append(t.comment)
    parts.append("Columns: " + ", ".join(humanize(c.name) for c in t.columns) + ".")
    nb = sorted(schema.neighbors(t.name))
    if nb:
        parts.append("Joins with: " + ", ".join(nb) + ".")
    return " ".join(parts)


def column_documents(t: Table, with_comments: bool = True) -> list[tuple[str, str]]:
    docs = []
    for c in t.columns:
        s = f"{humanize(t.name)} {humanize(c.name)} ({c.type})."
        if with_comments and c.comment:
            s += " " + c.comment
        if c.samples:
            s += " Values: " + ", ".join(c.samples) + "."
        docs.append((c.name, s))
    return docs
