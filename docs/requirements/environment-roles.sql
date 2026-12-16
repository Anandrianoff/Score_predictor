-- Run per database as its provisioning owner. Create the login roles separately.
-- Required psql variables: database, cluster_id, mode, app_role.
-- TEST main also requires train_role, dataset_state and dataset_version.
-- A temporary TEST database requires run_id and prepare_role.
\set ON_ERROR_STOP on

SELECT current_database() = :'database'
       AND CASE :'mode'
           WHEN 'dev' THEN current_database() = 'DbScore_test'
           WHEN 'test' THEN current_database() = 'DbScore'
           WHEN 'test-run' THEN lower(current_database()) NOT IN ('dbscore', 'dbscore_test', 'postgres')
           WHEN 'prod' THEN current_database() NOT IN ('DbScore_test', 'postgres')
           ELSE false
       END AS valid_target,
       :'mode' = 'test' AS main_test,
       :'mode' = 'test-run' AS temporary,
       :'mode' = 'dev' AS dev
\gset
\if :valid_target
\else
    \echo Refusing to configure this database for the selected mode
    SELECT 1 / 0;
\endif

\if :temporary
\else
    \set run_id ''
\endif

BEGIN;

-- Check that the supplied roles cannot bypass the grants via ownership or membership.
CREATE FUNCTION pg_temp.safe_score_role(candidate name) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT FROM pg_roles AS role
        JOIN pg_database AS db ON db.datname = current_database()
        WHERE role.rolname = candidate AND role.rolcanlogin
          AND NOT (role.rolsuper OR role.rolcreatedb OR role.rolcreaterole
                   OR role.rolreplication OR role.rolbypassrls)
          AND role.oid <> db.datdba
          AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member = role.oid)
    )
$$;

SELECT pg_temp.safe_score_role(:'app_role') AS valid_app \gset
\if :valid_app
\else
    \echo Application role must be a dedicated unprivileged login
    SELECT 1 / 0;
\endif
\if :main_test
    SELECT pg_temp.safe_score_role(:'train_role') AND :'train_role' <> :'app_role' AS valid_train \gset
    \if :valid_train
    \else
        \echo Training role must be a separate unprivileged login
        SELECT 1 / 0;
    \endif
\endif
\if :temporary
    SELECT pg_temp.safe_score_role(:'prepare_role') AND :'prepare_role' <> :'app_role'
           AND :'run_id' ~ '^[A-Za-z0-9_-]{1,48}$' AS valid_prepare \gset
    \if :valid_prepare
    \else
        \echo Preparation requires a separate unprivileged login and a run ID
        SELECT 1 / 0;
    \endif
\endif

REVOKE ALL ON DATABASE :"database" FROM PUBLIC, :"app_role";
GRANT CONNECT ON DATABASE :"database" TO :"app_role";
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM :"app_role";
GRANT USAGE ON SCHEMA public TO :"app_role";

-- The administrator runs this once per new database or freshly restored copy.
-- Use a unique guard row issued for that installation. Do not copy it from PROD.
CREATE SCHEMA score_guard;
REVOKE ALL ON SCHEMA score_guard FROM PUBLIC;
CREATE TABLE score_guard.identity (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    cluster_id text NOT NULL CHECK (cluster_id <> ''),
    run_id text
);
INSERT INTO score_guard.identity(cluster_id, run_id) VALUES (:'cluster_id', nullif(:'run_id', ''));
GRANT USAGE ON SCHEMA score_guard TO :"app_role";
GRANT SELECT ON score_guard.identity TO :"app_role";

\if :dev
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO :"app_role";
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO :"app_role";
    ALTER ROLE :"app_role" IN DATABASE :"database" SET default_transaction_read_only TO on;
\else
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"app_role";
    GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO :"app_role";
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_role";
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO :"app_role";
\endif

\if :main_test
    REVOKE ALL ON DATABASE :"database" FROM :"train_role";
    GRANT CONNECT ON DATABASE :"database" TO :"train_role";
    REVOKE ALL ON SCHEMA public FROM :"train_role";
    GRANT USAGE ON SCHEMA public, score_guard TO :"train_role";
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO :"train_role";
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO :"train_role";
    ALTER ROLE :"train_role" IN DATABASE :"database" SET default_transaction_read_only TO on;

    CREATE TABLE score_guard.dataset (
        singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
        state text NOT NULL CHECK (state IN ('clean', 'pending')),
        version text NOT NULL CHECK (version <> '')
    );
    INSERT INTO score_guard.dataset(state, version) VALUES (:'dataset_state', :'dataset_version');
    GRANT SELECT ON score_guard.dataset TO :"app_role", :"train_role";
    GRANT SELECT ON score_guard.identity TO :"train_role";
    GRANT UPDATE(version) ON score_guard.dataset TO :"app_role";
\endif

\if :temporary
    REVOKE ALL ON DATABASE :"database" FROM :"prepare_role";
    GRANT CONNECT ON DATABASE :"database" TO :"prepare_role";
    GRANT USAGE, CREATE ON SCHEMA public TO :"prepare_role";
    GRANT USAGE ON SCHEMA score_guard TO :"prepare_role";
    GRANT SELECT ON score_guard.identity TO :"prepare_role";
    ALTER DEFAULT PRIVILEGES FOR ROLE :"prepare_role" IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_role";
    ALTER DEFAULT PRIVILEGES FOR ROLE :"prepare_role" IN SCHEMA public
        GRANT USAGE ON SEQUENCES TO :"app_role";
\endif

COMMIT;
