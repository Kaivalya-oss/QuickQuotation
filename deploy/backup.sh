#!/bin/sh
# Encrypted backups of everything QuickQuotation needs to start again on an empty server: all the databases with
# their roles, the showrooms' files and passwords, and the settings file. Runs in the "backup" container.
#
#   qq-backup loop             every 6 hours (the container's normal job)
#   qq-backup now [tag]        one backup
#   qq-backup list             what there is
#   qq-backup test             proves the latest backup can be read back, in a spare database; changes nothing
#   qq-backup restore [id]     puts a backup back (default: the latest). server.sh stops the app first
#   qq-backup healthy          is the latest backup recent enough?
set -eu
EVERY=21600 RETRY=1800 LATE=32400
DONE=/state/last-backup TESTED=/state/last-test ALERTED=/state/alerted
export RESTIC_CACHE_DIR=/state/cache RESTIC_PROGRESS_FPS=0.1
KEEP_DAYS="${KEEP_DAYS:-30}"
umask 077
mkdir -p /state

say() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
age() { if [ -f "$1" ]; then echo $(( $(date +%s) - $(cat "$1") )); else echo 999999999; fi; }
# Deleted folders are always written out in full, never taken from a variable that could be empty.
clean_work() { rm -rf /state/work; }
new_work() { clean_work; mkdir -p /state/work; }
databases() { psql -XAtq -d postgres -v ON_ERROR_STOP=1 -c \
  "SELECT datname FROM pg_database WHERE datname = 'qq_control' OR datname ~ '^qq_sr_[0-9a-f]+\$' ORDER BY 1"; }

alert() {  # at most one email a day about a problem that goes on
  [ "$(age $ALERTED)" -gt 86400 ] || return 0
  from=$(printf %s "$ALERT_FROM" | sed 's/.*<\(.*\)>.*/\1/')
  printf 'From: QuickQuotation server <%s>\r\nTo: %s\r\nSubject: QuickQuotation: %s\r\n\r\n%s\r\n' "$from" "$ALERT_TO" "$1" \
    "$1 on the server for $DOMAIN. The app may still be working. On the server, run: sudo qq status and sudo qq logs backup" \
    > /tmp/alert
  if curl -sS --ssl-reqd --max-time 60 --url "smtp://$SMTP_HOST:$SMTP_PORT" --user "$SMTP_USER:$SMTP_PASSWORD" \
      --mail-from "$from" --mail-rcpt "$ALERT_TO" --upload-file /tmp/alert; then date +%s > "$ALERTED"
  else say "The alert email couldn't be sent either"; fi
}

# Only creates a store when there is certainly none: any other answer (wrong key, no network) is an error.
open_store() {
  code=0; restic cat config >/dev/null 2>/tmp/store-error || code=$?
  [ "$code" = 0 ] && return 0
  [ "$code" = 10 ] || { cat /tmp/store-error >&2; return 1; }
  say "Creating the backup store"; restic init
}

backup() {
  new_work
  open_store || return 1
  # Databases first, files second: a file can be newer than the database, never missing from it.
  pg_dumpall --globals-only > /state/work/roles.sql || return 1
  names=$(databases) || return 1
  for db in $names; do
    # Uncompressed, so the store keeps only what changed. Renamed once complete, so a half-made one is never kept.
    if pg_dump -Fc -Z0 "$db" > /state/work/partial; then mv /state/work/partial "/state/work/$db.dump"
    # A closed showroom's database can be deleted while we work. Anything else is a failure.
    elif databases | grep -qx "$db"; then return 1; fi
  done
  [ -s /state/work/qq_control.dump ] || { say "The main database is missing"; return 1; }
  restic unlock -q || return 1  # removes only locks whose owner is gone
  restic backup -q --host quickquotation --tag "$1" --exclude /state/work/partial \
    /state/work /data/secrets /data/storage /data/config || return 1
  clean_work
  # Deleted customers must leave the backups too, so nothing is kept longer than this.
  restic forget -q --host quickquotation --group-by host --keep-within "${KEEP_DAYS}d" --prune || return 1
  date +%s > "$DONE"; rm -f /state/alerted
  say "Backup finished ($(echo "$names" | wc -l) databases)"
}

test_backup() {
  new_work
  restic check -q || return 1
  restic restore -q latest --host quickquotation --target /state/work/out --include /state/work || return 1
  count=0
  for dump in /state/work/out/state/work/*.dump; do
    psql -Xq -d postgres -c 'DROP DATABASE IF EXISTS qq_backup_test WITH (FORCE)' -c 'CREATE DATABASE qq_backup_test' || return 1
    pg_restore --no-owner --no-acl --exit-on-error -d qq_backup_test "$dump" || return 1
    [ "$(psql -XAtq -d qq_backup_test -c 'SELECT count(*) FROM alembic_version')" = 1 ] || return 1
    count=$((count + 1))
  done
  psql -Xq -d postgres -c 'DROP DATABASE IF EXISTS qq_backup_test WITH (FORCE)'
  clean_work; date +%s > "$TESTED"
  say "The latest backup reads back correctly ($count databases)"
}

restore() {
  new_work
  say "Fetching backup $1"
  restic restore -q "$1" --host quickquotation --target /state/work/out || return 1
  from=/state/work/out; dumps=/state/work/out/state/work
  { [ -s "$dumps/qq_control.dump" ] && [ -s "$dumps/roles.sql" ] && [ -d "$from/data/secrets" ]; } \
    || { say "This backup isn't complete"; return 1; }
  # Roles that exist already are reported as errors and then given the backup's passwords, so errors are expected here.
  psql -Xq -d postgres -f "$dumps/roles.sql" > /dev/null 2> /state/restore-roles.log || true
  for dump in "$dumps"/*.dump; do
    db=$(basename "$dump" .dump)
    say "Restoring $db"
    psql -Xq -d postgres -c "DROP DATABASE IF EXISTS \"$db\" WITH (FORCE)" || return 1
    pg_restore --create --exit-on-error -d postgres "$dump" || return 1
  done
  find /data/secrets -mindepth 1 -delete
  find /data/storage -mindepth 1 -delete
  cp -a "$from/data/secrets/." /data/secrets/
  [ ! -d "$from/data/storage" ] || cp -a "$from/data/storage/." /data/storage/
  chown 10001:10001 /data/secrets /data/storage
  # Showrooms created after this backup: their database is still here, but nothing refers to it.
  for db in $(databases); do [ -f "$dumps/$db.dump" ] || say "NOTE: $db is newer than this backup and is now unused"; done
  clean_work
  say "Restored"
}

ready() {  # has the first set-up finished?
  [ "$(psql -XAtq -d qq_control -c "SELECT to_regclass('alembic_version') IS NOT NULL" 2>/dev/null)" = t ]
}

case "${1:-loop}" in
  loop)
    while :; do
      if [ "$(age $DONE)" -lt $EVERY ]; then sleep 300; continue; fi
      if [ "$(age $DONE)" -gt 900000000 ] && ! ready; then sleep 30; continue; fi
      if ! sh "$0" now scheduled; then
        say "BACKUP FAILED; trying again in 30 minutes"; alert "The backup failed"; sleep $RETRY
      elif [ "$(age $TESTED)" -gt 604800 ] && ! sh "$0" test; then
        say "TEST FAILED"; alert "A backup couldn't be read back"; sleep $RETRY
      fi
    done ;;
  now|test|restore)
    exec 9> /state/lock; flock 9  # one at a time
    case "$1" in now) backup "${2:-manual}" ;; test) test_backup ;; restore) restore "${2:-latest}" ;; esac ;;
  list) restic snapshots --host quickquotation --compact ;;
  latest-id) restic snapshots --host quickquotation --latest 1 --group-by host --json \
               | sed -n 's/.*"short_id":"\([0-9a-f]*\)".*/\1/p' ;;
  age) age $DONE ;;
  healthy) [ "$(age $DONE)" -lt $LATE ] ;;
  config) restic dump -q "${2:-latest}" /data/config/config.env ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
