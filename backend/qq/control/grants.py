"""What each running service may do in the control database. Applied after every migration run.

No service connects as the owner (qq_control): that role can change the schema and rewrite the audit log, so it is
used only to run migrations and the console procedures in scripts/. A right that isn't listed here isn't given.

    qq_api          the showroom API
    qq_admin        the Platform Admin API
    qq_jobs         background jobs (messages, reminders, subscriptions, clean-up)
    qq_provisioning the worker that creates showroom databases, and deletes those of closed showrooms

S, I, U, D = SELECT, INSERT, UPDATE, DELETE. "S(a,b)" = SELECT on those columns only.
"""
import re

from sqlalchemy import text

_AUDIT_WRITE = "I S(id,created_at)"  # append only; the columns the database fills in are read back on insert

GRANTS: dict[str, dict[str, str]] = {
    "qq_api": {
        "user_accounts": "S I U", "user_sessions": "S I U", "user_spent_tokens": "S I", "login_throttle": "S I U D",
        "password_resets": "S I D",
        "tenants": "S U", "tenant_memberships": "S I U", "tenant_databases": "S",
        "plans": "S", "plan_entitlements": "S", "subscriptions": "S", "subscription_payments": "S",
        # Orders only ask: the jobs service checks the money and changes the subscription.
        "billing_settings": "S", "online_orders": "S I U(next_check_at,provider_payment_id)", "credit_entries": "S",
        "tenant_credit_usage": "S I U", "plan_switches": "S I D",
        "tenant_legal_identity": "S", "legal_identity_change_requests": "S I U", "plan_change_requests": "S I U",
        "tenant_message_usage": "S I U",
        "platform_audit_log": _AUDIT_WRITE,
    },
    "qq_admin": {
        "platform_admin": "S U", "admin_sessions": "S I U", "admin_spent_tokens": "S I", "login_throttle": "S I U D",
        "user_accounts": "S(id,email,full_name,status)",  # never a password hash
        "tenants": "S I U", "tenant_memberships": "S I U", "tenant_databases": "S I U",
        "plans": "S I U", "plan_entitlements": "S I U D", "subscriptions": "S I U", "subscription_events": "S I",
        "subscription_payments": "S I", "subscription_notices": "S I", "tenant_legal_identity": "S I U",
        "legal_identity_change_requests": "S U", "plan_change_requests": "S U", "plan_switches": "S D",
        "tenant_message_usage": "S", "tenant_credit_usage": "S", "billing_settings": "S I U", "credit_entries": "S I",
        "online_orders": "S U",
        "platform_audit_log": "S I",
    },
    "qq_jobs": {
        "user_accounts": "S(id,email,full_name,status)", "user_sessions": "S(id,expires_at,revoked_at) D",
        "admin_sessions": "S(id,expires_at,revoked_at) D", "login_throttle": "S D",
        "password_resets": "S(expires_at) D",
        "tenants": "S", "tenant_memberships": "S", "tenant_databases": "S", "plans": "S", "plan_entitlements": "S",
        "subscriptions": "S I U", "subscription_events": "S I", "subscription_notices": "S I U",
        "subscription_payments": "S I", "online_orders": "S U", "credit_entries": "S I", "plan_switches": "S D",
        "plan_change_requests": "S U", "tenant_credit_usage": "S I U",
        "tenant_message_usage": "S I U", "platform_audit_log": _AUDIT_WRITE,
    },
    "qq_provisioning": {
        "tenants": "S U", "tenant_databases": "S U", "platform_audit_log": _AUDIT_WRITE,
        # Deleting a closed showroom's people and requests (provisioning/removal.py).
        "tenant_memberships": "S D", "user_accounts": "S(id) D", "user_sessions": "S(tenant_id) D",
        "legal_identity_change_requests": "S(tenant_id) D", "plan_change_requests": "S(tenant_id) D",
        "tenant_message_usage": "S(tenant_id) D", "tenant_credit_usage": "S(tenant_id) D",
        "plan_switches": "S(tenant_id) D",
    },
}
OWNER_ROLE = "qq_control"
_WORD = {"S": "SELECT", "I": "INSERT", "U": "UPDATE", "D": "DELETE"}


def statements(database: str, existing_tables: set[str], roles: set[str]) -> list[str]:
    q = '"' + database.replace('"', '""') + '"'
    out = [f"REVOKE ALL ON DATABASE {q} FROM PUBLIC", "REVOKE ALL ON SCHEMA public FROM PUBLIC"]
    for role in sorted(roles):
        out += [f"GRANT CONNECT ON DATABASE {q} TO {role}", f"GRANT USAGE ON SCHEMA public TO {role}",
                f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}"]
        for table, rights in GRANTS[role].items():
            if table in existing_tables:
                words = [f"{_WORD[kind]} ({cols})" if cols else _WORD[kind]
                         for kind, cols in re.findall(r"([SIUD])(?:\(([a-z_,]+)\))?", rights)]
                out.append(f"GRANT {', '.join(words)} ON {table} TO {role}")
    return out


def apply_grants(connection, require_roles: bool = True) -> None:
    """Runs inside the migration's own transaction, as the database owner."""
    database = connection.execute(text("SELECT current_database()")).scalar_one()
    tables = set(connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars())
    roles = set(connection.execute(text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:r)"),
                                   {"r": list(GRANTS)}).scalars())
    missing = set(GRANTS) - roles
    if missing and require_roles:
        raise RuntimeError(f"Create these database roles first (infra/postgres-init): {', '.join(sorted(missing))}")
    for statement in statements(database, tables, roles):
        connection.execute(text(statement))
