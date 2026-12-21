"""Control-plane tables: platform records only. No customer, vehicle, quotation or lead data lives here,
and no database password: tenant_databases holds references into the secrets store."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (ARRAY, BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer,
                        Numeric, SmallInteger, String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class ControlBase(DeclarativeBase):
    # Fetch server-set columns (ids, timestamps) back with RETURNING, so no lazy load is needed later.
    __mapper_args__ = {"eager_defaults": True}


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False)


def _updated() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp(),
                         onupdate=func.clock_timestamp(), nullable=False)


# ---------- accounts and sessions ----------

class UserAccount(ControlBase):
    __tablename__ = "user_accounts"
    __table_args__ = (CheckConstraint("status IN ('ACTIVE','LOCKED','DISABLED')", name="ck_user_accounts_status"),)
    id: Mapped[uuid.UUID] = _pk()
    email: Mapped[str] = mapped_column(CITEXT, unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class UserSession(ControlBase):
    """One sign-in. Refresh tokens rotate within it; reusing a spent refresh token revokes the session."""
    __tablename__ = "user_sessions"
    __table_args__ = (Index("idx_user_sessions_lookup", "user_id", "tenant_id",
                            postgresql_where=text("revoked_at IS NULL")),)
    id: Mapped[uuid.UUID] = _pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    previous_refresh_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = _created()
    last_refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(40))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))


class UserSpentToken(ControlBase):
    """Every refresh token a session has used up. Seeing one again (outside the reload grace) ends the session."""
    __tablename__ = "user_spent_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False,
                                                  index=True)


class PasswordReset(ControlBase):
    """An open password reset link (showroom/password_reset.py). Deleted once used; only the token's hash is kept."""
    __tablename__ = "password_resets"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False,
                                               index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PlatformAdmin(ControlBase):
    """Exactly one row, enforced by the unique, always-true singleton_guard."""
    __tablename__ = "platform_admin"
    __table_args__ = (CheckConstraint("singleton_guard = TRUE", name="ck_platform_admin_singleton"),)
    id: Mapped[uuid.UUID] = _pk()
    singleton_guard: Mapped[bool] = mapped_column(Boolean, unique=True, nullable=False, server_default=text("TRUE"))
    email: Mapped[str] = mapped_column(CITEXT, unique=True, nullable=False)
    full_name: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    mfa_last_used_step: Mapped[int | None] = mapped_column(BigInteger)
    recovery_code_hashes: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="ACTIVE")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class AdminSession(ControlBase):
    __tablename__ = "admin_sessions"
    id: Mapped[uuid.UUID] = _pk()
    admin_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("platform_admin.id", ondelete="CASCADE"), nullable=False)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    previous_refresh_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = _created()
    last_refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mfa_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(40))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))


class AdminSpentToken(ControlBase):
    __tablename__ = "admin_spent_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admin_sessions.id", ondelete="CASCADE"), nullable=False,
                                                  index=True)


class LoginThrottle(ControlBase):
    """Failed sign-ins per key ("acct:<email>", "ip:<addr>", "admin:<email>"); locks after too many."""
    __tablename__ = "login_throttle"
    key: Mapped[str] = mapped_column(String(320), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = _updated()


# ---------- showrooms and membership ----------

class Tenant(ControlBase):
    __tablename__ = "tenants"
    __table_args__ = (CheckConstraint("status IN ('PROVISIONING','AWAITING_OWNER','ACTIVE','SUSPENDED','CLOSED')",
                                      name="ck_tenants_status"),
                      CheckConstraint("delete_after IS NULL OR (status = 'CLOSED' AND closed_at IS NOT NULL)",
                                      name="ck_tenants_deletion"))
    id: Mapped[uuid.UUID] = _pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="PROVISIONING")
    suspended_reason: Mapped[str | None] = mapped_column(Text)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set once, when the showroom first opens; counts only until its first payment (entitlements.standing_of).
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Closing (admin/closing.py): its data is deleted at delete_after; deleted_at says it was.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_reason: Mapped[str | None] = mapped_column(Text)
    delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class TenantMembership(ControlBase):
    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_tenant_membership_email"),
        CheckConstraint("role IN ('OWNER','HEAD_OF_SALES','SALESPERSON')", name="ck_tenant_membership_role"),
        CheckConstraint("status IN ('INVITED','ACTIVE','DEACTIVATED')", name="ck_tenant_membership_status"),
        Index("idx_tenant_memberships_staff", "tenant_id", "role", "status",
              postgresql_where=text("role IN ('HEAD_OF_SALES','SALESPERSON')")),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user_accounts.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(CITEXT, nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="INVITED")
    invitation_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    invitation_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invited_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user_accounts.id", ondelete="SET NULL"))
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user_accounts.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class TenantDatabase(ControlBase):
    __tablename__ = "tenant_databases"
    __table_args__ = (CheckConstraint(
        "state IN ('REQUESTED','SECRETS_STORED','ROLES_CREATED','DATABASE_CREATED','PRIVILEGES_SET',"
        "'MIGRATED','READY','FAILED','DELETING','DELETED','AWAITING_DETAILS')", name="ck_tenant_databases_state"),
        CheckConstraint(
            "(held_by = 'PLATFORM' AND host IS NULL AND port IS NULL AND state <> 'AWAITING_DETAILS') OR "
            "(held_by = 'CUSTOMER' AND ((host IS NOT NULL AND port BETWEEN 1 AND 65535) "
            "OR state IN ('AWAITING_DETAILS','DELETING','DELETED')))", name="ck_tenant_databases_held_by"),
        # Two customers may use the same database name, each on their own server.
        Index("uq_tenant_databases_place", text("COALESCE(host, '')"), text("COALESCE(port, 0)"), "database_name",
              unique=True))
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    cluster_ref: Mapped[str] = mapped_column(String(60), nullable=False)
    # PLATFORM: on our server. CUSTOMER: on their own server, at host and port (qq/showroom_db/place.py).
    held_by: Mapped[str] = mapped_column(String(20), nullable=False, server_default="PLATFORM")
    host: Mapped[str | None] = mapped_column(String(255))
    port: Mapped[int | None] = mapped_column(Integer)
    database_name: Mapped[str] = mapped_column(String(63), nullable=False)
    owner_role_name: Mapped[str] = mapped_column(String(63), nullable=False)
    runtime_role_name: Mapped[str] = mapped_column(String(63), nullable=False)
    runtime_secret_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_secret_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(30), nullable=False, server_default="REQUESTED")
    failed_at_state: Mapped[str | None] = mapped_column(String(30))
    schema_version: Mapped[str | None] = mapped_column(String(64))
    last_error_code: Mapped[str | None] = mapped_column(String(60))
    provisioning_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


# ---------- plans, entitlements and subscriptions ----------

class Plan(ControlBase):
    __tablename__ = "plans"
    __table_args__ = (CheckConstraint("price >= 0", name="ck_plans_price"),)
    id: Mapped[uuid.UUID] = _pk()
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="INR")
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class PlanEntitlement(ControlBase):
    __tablename__ = "plan_entitlements"
    plan_code: Mapped[str] = mapped_column(ForeignKey("plans.code", ondelete="CASCADE", onupdate="CASCADE"),
                                           primary_key=True)
    feature_key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[object] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class Subscription(ControlBase):
    __tablename__ = "subscriptions"
    __table_args__ = (CheckConstraint("status IN ('PENDING','ACTIVE','PAST_DUE','GRACE','CANCELLED')",
                                      name="ck_subscriptions_status"),)
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True,
                                                 nullable=False)
    plan_code: Mapped[str] = mapped_column(ForeignKey("plans.code", onupdate="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, server_default="PENDING")
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set by the Platform Admin: at the end of the paid period the subscription ends (no overdue/grace stages).
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class SubscriptionEvent(ControlBase):
    __tablename__ = "subscription_events"
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)  # PLAN_CHANGED, STATUS_CHANGED
    old_value: Mapped[str | None] = mapped_column(String(60))
    new_value: Mapped[str | None] = mapped_column(String(60))
    actor: Mapped[str] = mapped_column(String(80), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


# ---------- platform audit ----------

class PlatformAuditLog(ControlBase):
    """Append-only. Never holds secrets or customer data."""
    __tablename__ = "platform_audit_log"
    id: Mapped[uuid.UUID] = _pk()
    actor_type: Mapped[str] = mapped_column(String(10), nullable=False)  # ADMIN, USER, SYSTEM
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(40))
    target_id: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSONB)
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created()


# ---------- legal identity (printed on quotations; verified by the Platform Admin) ----------

class TenantLegalIdentity(ControlBase):
    """The showroom's verified legal identity. Only the Platform Admin writes it (directly, or by approving a
    change request), so what is printed on quotations has always been checked."""
    __tablename__ = "tenant_legal_identity"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    legal_name: Mapped[str] = mapped_column(String(200), nullable=False)
    trade_name: Mapped[str | None] = mapped_column(String(200))
    gstin: Mapped[str | None] = mapped_column(String(15))
    address_line1: Mapped[str] = mapped_column(String(200), nullable=False)
    address_line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    pincode: Mapped[str] = mapped_column(String(6), nullable=False)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class LegalIdentityChangeRequest(ControlBase):
    __tablename__ = "legal_identity_change_requests"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','WITHDRAWN')", name="ck_legal_request_status"),
        # At most one pending request per showroom.
        Index("uq_legal_request_pending", "tenant_id", unique=True, postgresql_where=text("status = 'PENDING'")),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    proposed: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="PENDING")
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)  # membership id
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_reason: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class PlanChangeRequest(ControlBase):
    """An Owner asking to change plan; the Platform Admin decides. At most one is waiting per showroom."""
    __tablename__ = "plan_change_requests"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','WITHDRAWN')", name="ck_plan_request_status"),
        Index("uq_plan_request_pending", "tenant_id", unique=True, postgresql_where=text("status = 'PENDING'")),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    from_plan: Mapped[str | None] = mapped_column(String(40))
    to_plan: Mapped[str] = mapped_column(ForeignKey("plans.code", onupdate="CASCADE"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="PENDING")
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)  # membership id
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decided_reason: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


# ---------- message usage (Tier 1: the showroom's monthly allowance) ----------

class TenantMessageUsage(ControlBase):
    """One row per showroom, channel and IST month. The row is locked to serialise sends against the allowance;
    the counts are a cache of the showroom's own outbound_messages, which are the source of truth."""
    __tablename__ = "tenant_message_usage"
    __table_args__ = (
        UniqueConstraint("tenant_id", "channel", "period_key", name="uq_tenant_message_usage"),
        CheckConstraint("channel IN ('EMAIL','WHATSAPP')", name="ck_tenant_message_usage_channel"),
        CheckConstraint("messages_reserved >= 0 AND messages_consumed >= 0 AND messages_failed >= 0",
                        name="ck_tenant_message_usage_non_negative"),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(String(10), nullable=False)
    period_key: Mapped[str] = mapped_column(String(7), nullable=False)
    messages_limit: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    messages_reserved: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    messages_consumed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    messages_failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # How many of the reserved and consumed ones were paid for with a credit.
    messages_on_credit: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


# ---------- subscription payments and notices ----------

class SubscriptionPayment(ControlBase):
    """A payment recorded by the Platform Admin (until a payment provider is chosen). Each one buys whole months;
    the period it bought is stored with it."""
    __tablename__ = "subscription_payments"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_subscription_payments_amount"),
        CheckConstraint("months BETWEEN 0 AND 12", name="ck_subscription_payments_months"),
        CheckConstraint("method IN ('UPI','BANK_TRANSFER','CASH','CHEQUE','CARD','OTHER','ONLINE')",
                        name="ck_subscription_payments_method"),
        CheckConstraint("period_end > period_start", name="ck_subscription_payments_period"),
        UniqueConstraint("tenant_id", "reference", name="uq_subscription_payments_reference"),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    plan_code: Mapped[str] = mapped_column(String(40), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="INR")
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price_override_reason: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = _created()


class SubscriptionNotice(ControlBase):
    """Each billing notice is sent once per showroom and billing period (in-app and email together). sent_at is
    null while it waits for the subscriptions job (the admin API only queues notices)."""
    __tablename__ = "subscription_notices"
    __table_args__ = (UniqueConstraint("tenant_id", "kind", "period_end", name="uq_subscription_notices"),)
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


# ---------- online payments, message credits, scheduled plan switches ----------

class BillingSettings(ControlBase):
    """One row (id = 1), set by the Platform Admin. No price: credits aren't on sale."""
    __tablename__ = "billing_settings"
    __table_args__ = (CheckConstraint("id = 1", name="ck_billing_settings_single_row"),
                      CheckConstraint("credit_price > 0", name="ck_billing_settings_credit_price"))
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default="1")
    credit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    updated_at: Mapped[datetime] = _updated()


class OnlineOrder(ControlBase):
    """Something a showroom set out to pay for online. The showroom API only creates orders; the jobs service checks
    them with the provider and applies them. ATTENTION: paid, but it no longer fits, so the Platform Admin decides."""
    __tablename__ = "online_orders"
    __table_args__ = (
        CheckConstraint("amount >= 1", name="ck_online_orders_amount"),
        CheckConstraint("status IN ('CREATED','DONE','EXPIRED','ATTENTION','RESOLVED')", name="ck_online_orders_status"),
        CheckConstraint("(kind = 'CREDITS' AND credits > 0) OR (kind = 'PLAN' AND plan_code IS NOT NULL AND "
                        "months BETWEEN 1 AND 12) OR (kind = 'UPGRADE' AND plan_code IS NOT NULL AND from_plan IS "
                        "NOT NULL AND from_period_end IS NOT NULL)", name="ck_online_orders_kind"),
        Index("idx_online_orders_check", "next_check_at", postgresql_where=text("status = 'CREATED'")),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    plan_code: Mapped[str | None] = mapped_column(String(40))
    from_plan: Mapped[str | None] = mapped_column(String(40))
    from_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    months: Mapped[int | None] = mapped_column(Integer)
    credits: Mapped[int | None] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="INR")
    status: Mapped[str] = mapped_column(String(10), nullable=False, server_default="CREATED")
    provider: Mapped[str] = mapped_column(String(10), nullable=False)
    provider_order_id: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    provider_payment_id: Mapped[str | None] = mapped_column(String(60), unique=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)  # membership id
    next_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    problem: Mapped[str | None] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class CreditEntry(ControlBase):
    """Append-only: credits bought online (order_id) or given by the Platform Admin (added_by and reason)."""
    __tablename__ = "credit_entries"
    __table_args__ = (
        CheckConstraint("credits > 0", name="ck_credit_entries_positive"),
        CheckConstraint("order_id IS NOT NULL OR (added_by IS NOT NULL AND reason IS NOT NULL)",
                        name="ck_credit_entries_origin"),
    )
    id: Mapped[uuid.UUID] = _pk()
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False,
                                                 index=True)
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("online_orders.id"), unique=True)
    added_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class TenantCreditUsage(ControlBase):
    """How many credits a showroom's messages have used: a copy of its own records (control/credits.py)."""
    __tablename__ = "tenant_credit_usage"
    __table_args__ = (CheckConstraint("credits_used >= 0", name="ck_tenant_credit_usage"),)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    credits_used: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = _updated()


class PlanSwitch(ControlBase):
    """An Owner's move to a cheaper plan, waiting for the end of the period already paid for."""
    __tablename__ = "plan_switches"
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    plan_code: Mapped[str] = mapped_column(ForeignKey("plans.code", onupdate="CASCADE"), nullable=False)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requested_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = _created()
