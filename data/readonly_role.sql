-- Defence in depth: the assistant connects as a role that physically cannot write.
-- Run once as the database owner (Supabase: SQL editor), then put this role in DATABASE_URL.
CREATE ROLE sda_reader LOGIN PASSWORD 'change-me';
GRANT USAGE ON SCHEMA public TO sda_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO sda_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO sda_reader;
ALTER ROLE sda_reader SET default_transaction_read_only = on;
ALTER ROLE sda_reader SET statement_timeout = '15s';
