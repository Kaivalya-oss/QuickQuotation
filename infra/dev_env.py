"""Local development only: adds any missing secret to backend/.env with a fresh random value, and prints only the
names it added. Existing values are never changed.

    python infra/dev_env.py
"""
import secrets
from pathlib import Path

NAMES = ["QQ_DEV_SUPERUSER_PASSWORD", "QQ_DEV_CONTROL_PASSWORD", "QQ_DEV_PROVISIONER_PASSWORD", "QQ_DEV_API_PASSWORD",
         "QQ_DEV_ADMIN_PASSWORD", "QQ_DEV_JOBS_PASSWORD", "QQ_DEV_PROVISIONING_PASSWORD", "SHOWROOM_JWT_SIGNING_KEY",
         "ADMIN_JWT_SIGNING_KEY", "SECRETS_MASTER_KEY", "SECRETS_OWNER_KEY", "ADMIN_MFA_KEY"]

path = Path(__file__).resolve().parent.parent / "backend" / ".env"
text = path.read_text(encoding="utf-8") if path.exists() else "# Local development only. Never commit.\n"
have = {line.split("=", 1)[0].strip() for line in text.splitlines() if "=" in line and not line.startswith("#")}
new = [("APP_ENV", "development")] if "APP_ENV" not in have else []
new += [(n, secrets.token_urlsafe(36)) for n in NAMES if n not in have]
if new:
    path.write_text(text.rstrip("\n") + "\n" + "".join(f"{n}={v}\n" for n, v in new), encoding="utf-8", newline="\n")
print("Added: " + (", ".join(n for n, _ in new) or "nothing, all present"))
