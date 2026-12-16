# PostgreSQL for the server, plus the backup tools. The database and the backup service use the same image.
FROM postgres:16-alpine
RUN apk add --no-cache restic curl openssl
COPY deploy/db-tls.sh /docker-entrypoint-initdb.d/00-tls.sh
COPY infra/postgres-init/01-roles.sh /docker-entrypoint-initdb.d/01-roles.sh
COPY deploy/backup.sh /usr/local/bin/qq-backup
RUN chmod 755 /usr/local/bin/qq-backup
