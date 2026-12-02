"""Static validation of generated SQL before it touches the database.

Checks (in order):
  1. parses, exactly one statement
  2. statement is a read-only query (SELECT / WITH ... SELECT / set operations)
  3. no write / DDL / locking nodes anywhere in the tree (catches data-modifying CTEs, SELECT INTO)
  4. no dangerous functions (pg_sleep, file access, dblink, config changes, ...)
  5. no system catalogs (pg_catalog, information_schema, sqlite_master)
  6. every referenced table exists           -> "hallucinated table"
  7. every referenced column resolves         -> "hallucinated column"
Checks 6-7 produce error messages that are fed back to the LLM for self-correction.
"""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError
from sqlglot.optimizer.qualify import qualify

from sda.schema import Schema

WRITE_NODES = tuple(getattr(exp, n) for n in (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Merge", "TruncateTable", "Command",
    "Grant", "Revoke", "Copy", "Set", "Use", "Transaction", "Commit", "Rollback", "Into", "Lock",
    "LoadData", "Pragma", "Attach", "Detach", "Analyze") if hasattr(exp, n))

BLOCKED_FUNCTIONS = {
    "pg_sleep", "pg_sleep_for", "pg_sleep_until", "pg_read_file", "pg_read_binary_file", "pg_ls_dir",
    "pg_stat_file", "lo_import", "lo_export", "lo_get", "dblink", "dblink_exec", "set_config",
    "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf", "pg_rotate_logfile", "query_to_xml",
    "current_setting", "version", "current_version", "inet_server_addr", "inet_client_addr",
    "current_user", "session_user", "user", "current_role", "current_database", "current_schema",
    "load_extension", "readfile", "writefile",
}
SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}


@dataclass
class ValidationResult:
    ok: bool
    category: str = "ok"     # ok | parse_error | not_select | write_operation | dangerous_function |
                             # system_catalog | unknown_table | unknown_column
    message: str = ""

    @property
    def is_security_block(self) -> bool:
        return self.category in {"not_select", "write_operation", "dangerous_function", "system_catalog"}


def validate_sql(sql: str, schema: Schema | None, dialect: str = "postgres") -> ValidationResult:
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        return ValidationResult(False, "parse_error", "Empty SQL.")
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except ParseError as e:
        return ValidationResult(False, "parse_error", f"SQL does not parse: {str(e).splitlines()[0]}")
    if len(statements) != 1:
        return ValidationResult(False, "not_select", "Exactly one SQL statement is allowed.")
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        return ValidationResult(False, "not_select", f"Only SELECT queries are allowed (got {tree.key.upper()}).")
    for node in tree.walk():
        if isinstance(node, WRITE_NODES):
            return ValidationResult(False, "write_operation", f"Write/DDL operation {node.key.upper()} is not allowed.")
        if isinstance(node, exp.Lock):
            return ValidationResult(False, "write_operation", "Row locking (FOR UPDATE/SHARE) is not allowed.")
        if isinstance(node, exp.Func):
            # sqlglot maps some functions to typed nodes (version() -> CurrentVersion), so check all name forms
            names = {node.sql_name().lower(), node.sql(dialect=dialect).split("(")[0].strip().lower()}
            if isinstance(node, exp.Anonymous):
                names.add(node.name.lower())
            hit = names & BLOCKED_FUNCTIONS
            if hit:
                return ValidationResult(False, "dangerous_function", f"Function {hit.pop()}() is not allowed.")

    cte_names = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    tables = [t for t in tree.find_all(exp.Table) if t.name]
    for t in tables:
        if (t.db or "").lower() in SYSTEM_SCHEMAS or t.name.lower().startswith(("pg_", "sqlite_")):
            return ValidationResult(False, "system_catalog", f"System catalog {t.sql()} is not accessible.")

    if schema is None:
        return ValidationResult(True)
    known = {n.lower() for n in schema.tables}
    unknown = sorted({t.name for t in tables if t.name.lower() not in known and t.name not in cte_names})
    if unknown:
        return ValidationResult(False, "unknown_table",
                                f"Table(s) {', '.join(unknown)} do not exist. Use only tables from the schema.")
    checked = _sqlite_double_quoted_strings(tree.copy(), schema) if dialect == "sqlite" else tree.copy()
    try:
        qualify(checked, schema=_mapping(schema), dialect=dialect, validate_qualify_columns=True,
                identify=False, quote_identifiers=False)
    except OptimizeError as e:
        msg = str(e)
        if "could not be resolved" in msg or "Unknown column" in msg or "Column" in msg:
            return ValidationResult(False, "unknown_column", f"{msg}. Use only columns from the schema.")
    except Exception:  # qualify is best-effort; never block a query because the checker itself failed
        pass
    return ValidationResult(True)


def _sqlite_double_quoted_strings(tree: exp.Expression, schema: Schema) -> exp.Expression:
    """SQLite treats "text" as a string literal when no column of that name exists (legacy behaviour that
    Spider's gold SQL and LLMs both use). Mirror that before column resolution, so `name = "Book"` is not
    reported as a hallucinated column. Qualified names (T1."x") and real column names are left alone."""
    columns = {c.name.lower() for t in schema.tables.values() for c in t.columns}
    aliases = {a.alias.lower() for a in tree.find_all(exp.Alias) if a.alias}
    for col in list(tree.find_all(exp.Column)):
        ident = col.this
        if (isinstance(ident, exp.Identifier) and ident.quoted and not col.table
                and ident.name.lower() not in columns and ident.name.lower() not in aliases):
            col.replace(exp.Literal.string(ident.name))
    return tree


_MAP_CACHE: dict[int, dict] = {}


def _mapping(schema: Schema) -> dict:
    key = id(schema)
    if key not in _MAP_CACHE:
        _MAP_CACHE[key] = schema.as_sqlglot_mapping()
    return _MAP_CACHE[key]


def tables_in_sql(sql: str, dialect: str = "postgres") -> set[str]:
    """Physical tables referenced by a query (CTE names excluded). Used to derive gold tables."""
    tree = sqlglot.parse_one(sql, read=dialect)
    ctes = {c.alias_or_name for c in tree.find_all(exp.CTE)}
    return {t.name for t in tree.find_all(exp.Table) if t.name and t.name not in ctes}
