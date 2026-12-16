#!/bin/sh
# Creates the platform's database roles and control databases. Runs on the local database's first start, and is
# safe to run again (it creates what is missing and resets the passwords to the configured ones).
#   qq_control       owns the control databases. Migrations and console procedures only; no service uses it
#   qq_provisioner   creates showroom databases and their roles; owns nothing else
#   qq_api, qq_admin, qq_jobs, qq_provisioning
#                    one per service; their rights are in backend/qq/control/grants.py, applied by migrations
set -eu
DATABASES="${QQ_CONTROL_DATABASES:-qq_control qq_control_test}"  # production sets only qq_control

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v control_pw="$QQ_CONTROL_PASSWORD" -v prov_pw="$QQ_PROVISIONER_PASSWORD" -v api_pw="$QQ_API_PASSWORD" \
  -v admin_pw="$QQ_ADMIN_PASSWORD" -v jobs_pw="$QQ_JOBS_PASSWORD" -v provisioning_pw="$QQ_PROVISIONING_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE %I', r) FROM unnest(ARRAY['qq_control', 'qq_provisioner', 'qq_api', 'qq_admin', 'qq_jobs',
  'qq_provisioning']) r WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) \gexec
ALTER ROLE qq_control LOGIN PASSWORD :'control_pw';
ALTER ROLE qq_provisioner LOGIN CREATEDB CREATEROLE PASSWORD :'prov_pw';
ALTER ROLE qq_api LOGIN PASSWORD :'api_pw';
ALTER ROLE qq_admin LOGIN PASSWORD :'admin_pw';
ALTER ROLE qq_jobs LOGIN PASSWORD :'jobs_pw';
ALTER ROLE qq_provisioning LOGIN PASSWORD :'provisioning_pw';
SQL

for db in $DATABASES; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres -v db="$db" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER qq_control', :'db')
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
REVOKE CONNECT ON DATABASE :"db" FROM PUBLIC;
SQL
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" <<'SQL'
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
SQL
done
