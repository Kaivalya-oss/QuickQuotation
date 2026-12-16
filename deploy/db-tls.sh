#!/bin/sh
# First start of the database: makes its own certificate and accepts only encrypted connections from other containers.
set -eu
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=postgres" \
  -keyout "$PGDATA/server.key" -out "$PGDATA/server.crt" 2>/dev/null
chmod 600 "$PGDATA/server.key"
echo "ssl = on" >> "$PGDATA/postgresql.conf"
sed -i 's/^host\([[:space:]]\+all[[:space:]]\+all[[:space:]]\+all\)/hostssl\1/' "$PGDATA/pg_hba.conf"
