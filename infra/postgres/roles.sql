-- Least privilege in the ais database, applied at every start by the db-roles service
-- (idempotent). psql variables: ais_password, api_password (from .env, never committed).

-- The owner role keeps the password of .env, even on a volume created with an older one.
ALTER ROLE ais PASSWORD :'ais_password';

-- Read-only role of the API: it serves, it never writes.
SELECT 'CREATE ROLE ais_api LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ais_api')
\gexec
ALTER ROLE ais_api WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD :'api_password';
ALTER ROLE ais_api SET statement_timeout = '30s';
ALTER ROLE ais_api SET default_transaction_read_only = on;

REVOKE ALL ON DATABASE ais FROM PUBLIC;
GRANT CONNECT ON DATABASE ais TO ais, ais_api;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ais_api;  -- PostGIS functions used by the zone filters

CREATE SCHEMA IF NOT EXISTS serving AUTHORIZATION ais;
CREATE SCHEMA IF NOT EXISTS analytics AUTHORIZATION ais;
CREATE SCHEMA IF NOT EXISTS ml AUTHORIZATION ais;
GRANT USAGE ON SCHEMA serving, analytics, ml TO ais_api;
GRANT SELECT ON ALL TABLES IN SCHEMA serving, analytics, ml TO ais_api;
-- Tables created later by dbt, hot-state and the DMA pipeline (all as ais) are readable too.
ALTER DEFAULT PRIVILEGES FOR ROLE ais IN SCHEMA serving, analytics, ml GRANT SELECT ON TABLES TO ais_api;
