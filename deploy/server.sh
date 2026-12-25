#!/bin/bash
# Runs QuickQuotation on its server. After "prepare", the short form is: sudo qq <command>
#
#   prepare          once, on a new Ubuntu server: Docker, spare memory, automatic security updates
#   configure        asks for the settings and makes the passwords (run again to change a setting)
#   deploy           builds and starts this version; also installs an update (it backs up first)
#   payments         turns online payments on or off (needs a live Razorpay account)
#   create-admin     creates your Platform Admin sign-in
#   reset-admin-password  if you forget the admin password
#   reset-admin-mfa  if you lose your phone and the recovery codes
#   connect-database  connects a showroom that keeps its database on its own server
#   status           is everything running, and when was the last backup?
#   logs [service]   recent messages
#   backup           back up now
#   backups          list the backups
#   test-backup      prove that the latest backup can be read back
#   restore [id]     go back to a backup (asks first)
#   recovery-sheet   shows the four things to keep somewhere safe
#   recover          on a NEW server: rebuild everything from the backups, using the recovery sheet
#   stop | start     stop or start the app
set -euo pipefail
HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
export QQ_CONFIG_DIR="${QQ_CONFIG_DIR:-/etc/quickquotation}"
CONFIG="$QQ_CONFIG_DIR/config.env"
PROJECT="${QQ_PROJECT:-quickquotation}"
FILES=(-f "$HERE/compose.yml"); [ -z "${QQ_EXTRA_COMPOSE:-}" ] || FILES+=(-f "$QQ_EXTRA_COMPOSE")
APP=(web api admin-api jobs provisioning)

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }
dc() { docker compose -p "$PROJECT" "${FILES[@]}" --env-file "$CONFIG" "$@"; }
need_config() { [ -f "$CONFIG" ] || die "Run 'configure' first (with sudo)."; }
value() { if [ -f "$CONFIG" ]; then sed -n "s/^$1='\(.*\)'\$/\1/p" "$CONFIG" | tail -1; fi; }
sure() { local a; read -rp "$1 Type yes to continue: " a; [ "$a" = yes ] || die "Nothing was changed."; }
# These read nothing from the keyboard: otherwise they would swallow the answer to the next question.
backup_tool() { dc exec -T backup qq-backup "$@" </dev/null; }

put() {  # put NAME VALUE: writes one setting, keeping the others
  case "$2" in *"'"*|*$'\n'*) die "$1 can't contain a quote mark (')." ;; esac
  mkdir -p "$QQ_CONFIG_DIR"; chmod 700 "$QQ_CONFIG_DIR"
  (umask 077; { [ ! -f "$CONFIG" ] || grep -v "^$1=" "$CONFIG" || true; printf "%s='%s'\n" "$1" "$2"; } > "$CONFIG.tmp")
  mv "$CONFIG.tmp" "$CONFIG"
}

ask() {  # ask NAME "question" [pattern] [default]
  local now answer; now="$(value "$1")"; now="${now:-${4:-}}"
  while :; do
    read -rp "$2${now:+ [$now]}: " answer || die "No answer for $1."
    answer="${answer:-$now}"
    if [[ "$answer" =~ ${3:-.} ]]; then put "$1" "$answer"; return; fi
    echo "  That doesn't look right. Please try again."
  done
}

ask_secret() {  # never shown
  local now answer; now="$(value "$1")"
  while :; do
    read -rsp "$2${now:+ [press Enter to keep the current one]}: " answer || die "No answer for $1."; echo
    answer="${answer:-$now}"
    [ -z "$answer" ] || { put "$1" "$answer"; return; }
  done
}

make_secrets() {
  local name
  for name in DB_SUPERUSER_PASSWORD CONTROL_DB_PASSWORD PROVISIONER_DB_PASSWORD API_DB_PASSWORD ADMIN_DB_PASSWORD \
      JOBS_DB_PASSWORD PROVISIONING_DB_PASSWORD SHOWROOM_JWT_SIGNING_KEY ADMIN_JWT_SIGNING_KEY SECRETS_MASTER_KEY \
      SECRETS_OWNER_KEY ADMIN_MFA_KEY BACKUP_PASSWORD; do
    [ -n "$(value $name)" ] || put $name "$(openssl rand -hex 32)"
  done
}

ask_backup_place() {
  ask BACKUP_REPOSITORY "Backup address (s3:https://s3.ap-south-1.amazonaws.com/YOUR-BUCKET/quickquotation)" '^(s3:https://|/)'
  ask BACKUP_KEY_ID "Backup access key ID"
  ask_secret BACKUP_KEY_SECRET "Backup secret access key"
}

wait_healthy() {
  local s id state tries
  for s in postgres "$@"; do
    for tries in $(seq 1 90); do
      id="$(dc ps -aq "$s")"; state=missing
      [ -z "$id" ] || state="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}} {{.RestartCount}}' "$id")"
      case "$state" in
        "healthy "*) break ;;
        "running 0") [ "$tries" -lt 4 ] || break ;;  # no health check: it counts once it has stayed up
      esac
      if [ "$tries" = 90 ] || [[ "$state" =~ ^(restarting|exited|running|unhealthy)\ [1-9] ]]; then
        dc logs --tail 25 "$s"; die "The $s service didn't start. Its last messages are above."
      fi
      sleep 2
    done
  done
}

migrate() {
  say "Updating the databases"
  dc run --rm -T console python -m alembic -c alembic_control.ini upgrade head </dev/null
  if [ "$(dc exec -T postgres psql -U qq_superuser -d qq_control -XAtqc 'SELECT count(*) FROM plans' </dev/null | tr -d '\r')" = 0 ]; then
    dc run --rm -T console python -m scripts.seed_plans </dev/null
  fi
  dc run --rm -T provisioning python -m qq.provisioning.upgrade </dev/null \
    || die "A showroom's database couldn't be updated, so this version wasn't started. See the message above."
}

start_all() {
  say "Starting"
  dc up -d --no-build --remove-orphans postgres "${APP[@]}" backup
  wait_healthy "${APP[@]}"
}

prepare() {
  [ "$(id -u)" = 0 ] || die "Use sudo."
  . /etc/os-release; [ "$ID" = ubuntu ] || die "This is for an Ubuntu server."
  export DEBIAN_FRONTEND=noninteractive
  say "Installing Docker and updates"
  apt-get update -q; apt-get upgrade -yq
  apt-get install -yq docker.io docker-compose-v2 docker-buildx unattended-upgrades openssl
  systemctl enable --now docker
  # Security updates install themselves; a restart they need happens at 3 am Indian time.
  cat > /etc/apt/apt.conf.d/52quickquotation <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "21:30";
CONF
  timedatectl set-timezone UTC
  if ! swapon --show | grep -q /swapfile; then
    say "Adding 2 GB of spare memory on disk"
    fallocate -l 2G /swapfile; chmod 600 /swapfile; mkswap /swapfile; swapon /swapfile
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    echo 'vm.swappiness=10' > /etc/sysctl.d/90-quickquotation.conf; sysctl -q --system
  fi
  ln -sf "$HERE/server.sh" /usr/local/bin/qq
  say "Ready. Next: sudo qq configure"
}

payments() {
  need_config
  say "Online payments (now: $(value PAYMENTS_BACKEND | grep . || echo off))"
  ask PAYMENTS_BACKEND "Type razorpay to turn them on, or off" '^(razorpay|off)$' off
  if [ "$(value PAYMENTS_BACKEND)" = razorpay ]; then
    ask RAZORPAY_KEY_ID "Key ID, from Razorpay's Live mode (starts with rzp_live_)" '^rzp_live_[A-Za-z0-9]+$'
    ask_secret RAZORPAY_KEY_SECRET "Key secret (from the same place)"
  fi
  say "Saved. Run 'start' to use it."
}

configure() {
  say "Settings (press Enter to keep the value in brackets)"
  ask DOMAIN "Your web address, without www (example.in)" '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]+$'
  ask CONTACT_EMAIL "Your own email, for server warnings" '^[^ @]+@[^ @]+\.[^ @]+$'
  ask EMAIL_SMTP_HOST "Email server" '^[a-zA-Z0-9.-]+$' smtp.gmail.com
  ask EMAIL_SMTP_PORT "Email server port" '^[0-9]+$' 587
  ask EMAIL_SMTP_USER "Email user name (for Gmail, your full Gmail address)"
  ask_secret EMAIL_API_KEY "Email password (for Gmail, the 16-letter app password, not your normal one)"
  local sender; sender="$(value EMAIL_SMTP_USER)"  # Gmail only sends from its own address
  [[ "$sender" == *@* ]] || sender="no-reply@$(value DOMAIN)"
  ask EMAIL_FROM_ADDRESS "Send emails from" '^[^<>@]+<[^ @]+@[^ @]+\.[^ @]+>$' "QuickQuotation <$sender>"
  ask_backup_place
  ask BACKUP_KEEP_DAYS "Keep backups for how many days (7 to 99)" '^([7-9]|[1-9][0-9])$' 30
  make_secrets
  say "Saved. Now run 'recovery-sheet' and keep what it shows somewhere safe, then 'deploy'."
}

deploy() {  # deploy [--without-backup]
  need_config; make_secrets
  say "Building this version (several minutes the first time)"
  dc build api postgres web
  if [ -n "$(dc ps -q --status running postgres)" ] && [ "${1:-}" != --without-backup ]; then
    say "Backing up before the update"
    dc up -d --no-build --no-recreate backup
    backup_tool now before-update || die "The backup failed, so nothing was updated."
  fi
  dc up -d --no-build postgres; wait_healthy
  migrate
  start_all
  docker image prune -f >/dev/null
  say "Running: https://app.$(value DOMAIN) (showrooms), https://admin.$(value DOMAIN) (you), https://$(value DOMAIN) (website)"
}

status() {
  need_config
  dc ps --format 'table {{.Service}}\t{{.Status}}'
  local seconds; seconds="$(backup_tool age 2>/dev/null | tr -d '\r' || echo 999999999)"
  echo
  if [ "$seconds" -gt 900000000 ]; then echo "Last backup: NONE YET"
  elif [ "$seconds" -gt 32400 ]; then echo "Last backup: $((seconds / 3600)) hours ago. TOO OLD: run 'logs backup'"
  else echo "Last backup: $((seconds / 60)) minutes ago"; fi
  df -h / | awk 'NR==2 {print "Disk: " $5 " used, " $4 " free"}'
  if command -v free >/dev/null; then free -m | awk '/Mem/ {print "Memory: " $3 " of " $2 " MB used"}'; fi
}

put_back() {  # the databases and files of one backup, then whatever is newer in this version
  dc stop "${APP[@]}" backup
  dc up -d --no-build postgres; wait_healthy
  dc run --rm -T backup restore "$1" </dev/null || die "The restore didn't finish, and the app is stopped. Run 'restore' again."
  migrate
  start_all
}

restore() {
  need_config; dc up -d --no-build postgres backup; wait_healthy
  backup_tool list
  # Settled before the safety copy is made, or "latest" would mean that copy.
  local id="${1:-$(backup_tool latest-id | tr -d '\r')}"
  [ -n "$id" ] || die "There is no backup."
  echo; echo "Everything entered after backup $id will be lost."
  echo "A customer who was deleted after it will be back: delete them again."
  sure "Go back to backup $id?"
  say "Keeping a copy of how things are now"
  backup_tool now before-restore || sure "That copy failed, so this can't be undone."
  put_back "$id"
  say "Restored."
}

recovery_sheet() {
  need_config
  say "Keep these four somewhere safe, away from this server: a password manager, or on paper."
  echo "With them, everything can be rebuilt. Without them, nobody can read the backups."
  echo
  local name; for name in BACKUP_REPOSITORY BACKUP_KEY_ID BACKUP_KEY_SECRET BACKUP_PASSWORD; do echo "$name: $(value $name)"; done
}

recover() {
  [ ! -f "$CONFIG" ] || die "This server already has settings. Use 'restore' here."
  say "Rebuilding from the backups. Use the four values on your recovery sheet."
  recovered=0
  trap '[ "$recovered" = 1 ] || rm -f "${CONFIG:?}" "${CONFIG:?}.new"' EXIT
  ask_backup_place; ask_secret BACKUP_PASSWORD "Backup password"
  local place key secret name
  place="$(value BACKUP_REPOSITORY)"; key="$(value BACKUP_KEY_ID)"; secret="$(value BACKUP_KEY_SECRET)"
  # Only so that the backup tool can start; the real settings come out of the backup.
  for name in DOMAIN CONTACT_EMAIL EMAIL_SMTP_HOST EMAIL_SMTP_USER EMAIL_API_KEY EMAIL_FROM_ADDRESS; do put $name placeholder; done
  make_secrets
  dc build postgres
  (umask 077; dc run --rm -T --no-deps backup config </dev/null > "$CONFIG.new") || die "Couldn't read the backups. Check the four values."
  grep -q "^SECRETS_MASTER_KEY='..*'" "$CONFIG.new" || die "The settings in the backup aren't complete."
  mv "$CONFIG.new" "$CONFIG"; recovered=1
  put BACKUP_REPOSITORY "$place"; put BACKUP_KEY_ID "$key"; put BACKUP_KEY_SECRET "$secret"
  dc build api web
  put_back latest
  say "Rebuilt. If this server has a new IP address, point the web address at it."
}

cmd="${1:-help}"; shift || true
case "$cmd" in
  prepare|configure|payments|deploy|status|restore|recover) "$cmd" "$@" ;;
  recovery-sheet) recovery_sheet ;;
  create-admin)
    need_config; read -rp "Your email: " email
    dc run --rm console python -m scripts.platform_admin create --email "$email" ;;
  reset-admin-password) need_config; dc run --rm console python -m scripts.platform_admin reset-password ;;
  reset-admin-mfa) need_config; dc run --rm console python -m scripts.platform_admin reset-mfa ;;
  connect-database) need_config; dc run --rm provisioning python -m qq.provisioning.customer_db ;;
  logs) need_config; dc logs --tail 100 "$@" ;;
  backup) need_config; backup_tool now manual ;;
  backups) need_config; backup_tool list ;;
  test-backup) need_config; backup_tool test ;;
  stop) need_config; dc stop ;;
  start) need_config; start_all ;;
  *) awk 'NR > 1 { if (!/^#/) exit; print }' "$HERE/server.sh" ;;
esac
