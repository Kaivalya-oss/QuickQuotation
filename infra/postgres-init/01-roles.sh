#!/bin/sh
# Creates the two platform roles on first start of the local database.
#   qq_control      owns the control-plane databases (qq_control, qq_control_test)
#   qq_provisioner  creates showroom databases and their roles; owns nothing else
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v control_pw="$QQ_CONTROL_PASSWORD" -v prov_pw="$QQ_PROVISIONER_PASSWORD" <<'SQL'
CREATE ROLE qq_control LOGIN PASSWORD :'control_pw';
CREATE ROLE qq_provisioner LOGIN CREATEDB CREATEROLE PASSWORD :'prov_pw';
CREATE DATABASE qq_control OWNER qq_control;
CREATE DATABASE qq_control_test OWNER qq_control;
REVOKE CONNECT ON DATABASE qq_control FROM PUBLIC;
REVOKE CONNECT ON DATABASE qq_control_test FROM PUBLIC;
GRANT CONNECT ON DATABASE qq_control, qq_control_test TO qq_control;
SQL

for db in qq_control qq_control_test; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" <<'SQL'
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
SQL
done
