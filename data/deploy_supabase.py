"""Deploy the e-commerce database to Supabase (or any hosted Postgres) safely.

* Everything goes into a dedicated schema (default `sda`), so seeding never drops or touches `public`
  or any other object in the project.
* A login role `sda_reader` gets SELECT on that schema only, read-only transactions by default, a
  statement timeout and `search_path` set to the schema. The assistant connects as this role.

    SUPABASE_ADMIN_URL='postgresql://postgres.<ref>:<password>@<host>:5432/postgres' \
    SDA_READER_PASSWORD='<new strong password>' \
    python -m data.deploy_supabase

Then put the printed read-only URL into .env as DATABASE_URL, set SDA_DB_SCHEMA=sda, and run
`make gold test` against it. (Use the session pooler / direct connection: transaction-mode poolers drop
per-session settings such as search_path.)
"""
from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit, urlunsplit

import psycopg2
from psycopg2 import sql

from data import seed

ROLE = "sda_reader"


def main():
    admin = os.environ.get("SUPABASE_ADMIN_URL")
    password = os.environ.get("SDA_READER_PASSWORD")
    schema = os.environ.get("SDA_DB_SCHEMA", "sda")
    if not admin or not password:
        sys.exit("Set SUPABASE_ADMIN_URL and SDA_READER_PASSWORD (see the module docstring).")
    if schema == "public":
        sys.exit("Refusing to deploy into `public` on a shared project; use a dedicated schema.")
    print(f"seeding schema {schema!r} ...")
    seed.main(database_url=admin, schema=schema)
    conn = psycopg2.connect(admin)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,))
        verb = "ALTER" if cur.fetchone() else "CREATE"
        cur.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD %s").format(sql.Identifier(ROLE)), (password,))
        s, r = sql.Identifier(schema), sql.Identifier(ROLE)
        for stmt in ("GRANT USAGE ON SCHEMA {s} TO {r}",
                     "GRANT SELECT ON ALL TABLES IN SCHEMA {s} TO {r}",
                     "ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT SELECT ON TABLES TO {r}",
                     "REVOKE CREATE ON SCHEMA {s} FROM {r}",
                     "ALTER ROLE {r} SET default_transaction_read_only = on",
                     "ALTER ROLE {r} SET statement_timeout = '15s'",
                     "ALTER ROLE {r} SET search_path = {s}"):
            cur.execute(sql.SQL(stmt).format(s=s, r=r))
    conn.close()
    u = urlsplit(admin)
    reader = urlunsplit(u._replace(netloc=f"{ROLE}:<password>@{u.hostname}" + (f":{u.port}" if u.port else "")))
    print("done. Read-only connection for .env:")
    print(f"  DATABASE_URL={reader}")
    print(f"  SDA_DB_SCHEMA={schema}")


if __name__ == "__main__":
    main()
