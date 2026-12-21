"""Configuration, read from the environment (and backend/.env in development).

Database URLs are assembled from parts so passwords never appear in a URL string in config files.
"""
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # No default on purpose: a deployment that forgets it must not quietly run with development behaviour.
    app_env: Literal["development", "test", "production"] = Field(alias="APP_ENV")

    # Database server(s). In development one local server plays both roles.
    db_host: str = Field("127.0.0.1", alias="DB_HOST")
    db_port: int = Field(55432, alias="DB_PORT")
    db_sslmode: str = Field("disable", alias="DB_SSLMODE")
    # Databases kept by customers on their own servers (qq/showroom_db/place.py). Their certificates are checked
    # against the public authorities and this file, which holds Amazon RDS's (added by the Dockerfile).
    customer_db_tls: Literal["verify-full", "disable"] = Field("verify-full", alias="CUSTOMER_DB_TLS")
    customer_db_ca_file: Path = Field(Path("/etc/ssl/qq/amazon-rds.pem"), alias="CUSTOMER_DB_CA_FILE")
    control_db_name: str = Field("qq_control", alias="CONTROL_DB_NAME")
    control_db_user: str = Field("qq_control", alias="CONTROL_DB_USER")
    control_db_password: SecretStr = Field(
        validation_alias=AliasChoices("CONTROL_DB_PASSWORD", "QQ_DEV_CONTROL_PASSWORD"))
    # Only the provisioning worker is given this one (see qq/process.py).
    provisioner_db_user: str = Field("qq_provisioner", alias="PROVISIONER_DB_USER")
    provisioner_db_password: SecretStr | None = Field(
        None, validation_alias=AliasChoices("PROVISIONER_DB_PASSWORD", "QQ_DEV_PROVISIONER_PASSWORD"))
    showroom_db_prefix: str = Field("qq_sr_", alias="SHOWROOM_DB_PREFIX")
    cluster_ref: str = Field("local-1", alias="SHOWROOM_CLUSTER_DEFAULT_REF")
    db_nullpool: bool = Field(False, alias="DB_NULLPOOL")

    # Secrets store: "local" encrypts files under secrets_dir. Three separate keys, so each process can be given
    # only what it needs: showroom runtime passwords, showroom owner-role passwords, the admin's MFA secret.
    secrets_master_key: SecretStr | None = Field(None, alias="SECRETS_MASTER_KEY")
    secrets_owner_key: SecretStr | None = Field(None, alias="SECRETS_OWNER_KEY")
    admin_mfa_key: SecretStr | None = Field(None, alias="ADMIN_MFA_KEY")
    secrets_dir: Path = Field(BACKEND_DIR / ".secrets", alias="SECRETS_DIR")

    # Tokens
    showroom_jwt_key: SecretStr | None = Field(None, alias="SHOWROOM_JWT_SIGNING_KEY")
    admin_jwt_key: SecretStr | None = Field(None, alias="ADMIN_JWT_SIGNING_KEY")
    access_token_ttl: int = Field(900, alias="ACCESS_TOKEN_TTL_SECONDS")
    refresh_token_ttl: int = Field(30 * 24 * 3600, alias="REFRESH_TOKEN_TTL_SECONDS")
    admin_refresh_token_ttl: int = Field(12 * 3600, alias="ADMIN_REFRESH_TOKEN_TTL_SECONDS")
    mfa_challenge_ttl: int = Field(300, alias="MFA_CHALLENGE_TTL_SECONDS")
    invitation_ttl_hours: int = Field(72, alias="INVITATION_TTL_HOURS")
    password_reset_ttl_minutes: int = Field(60, alias="PASSWORD_RESET_TTL_MINUTES")
    expose_invitation_token: bool = Field(False, alias="EXPOSE_INVITATION_TOKEN_IN_RESPONSE")

    # Sign-in throttling
    max_failed_logins: int = Field(5, alias="MAX_FAILED_LOGINS")  # per account
    # Per internet address. Higher, because a whole showroom (or a mobile network) shares one.
    max_failed_logins_per_address: int = Field(30, alias="MAX_FAILED_LOGINS_PER_ADDRESS")
    lockout_minutes: int = Field(15, alias="LOCKOUT_MINUTES")

    # New passwords are checked against known breaches (qq/passwords.py). "off" is refused in production.
    breached_password_check: Literal["hibp", "off"] = Field("hibp", alias="BREACHED_PASSWORD_CHECK")

    # Online payments (qq/payments.py). Given to the showroom API and the jobs service only.
    payments_backend: Literal["off", "razorpay", "test"] = Field("off", alias="PAYMENTS_BACKEND")
    razorpay_key_id: str = Field("", alias="RAZORPAY_KEY_ID")
    razorpay_key_secret: SecretStr | None = Field(None, alias="RAZORPAY_KEY_SECRET")

    cors_origins: str = Field("", alias="CORS_ALLOWED_ORIGINS")

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def db_connect_args(self) -> dict:
        """TLS for every database connection. Use it wherever an engine is created."""
        return {} if self.db_sslmode == "disable" else {"ssl": self.db_sslmode}

    def control_url(self, database: str | None = None) -> str:
        return self._url(self.control_db_user, self.control_db_password, database or self.control_db_name)

    def _url(self, user: str, password: SecretStr, database: str) -> str:
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+asyncpg", username=user, password=password.get_secret_value(),
            host=self.db_host, port=self.db_port, database=database,
        ).render_as_string(hide_password=False)


def required(value: SecretStr | None, name: str) -> str:
    """A secret this process must have been given."""
    if value is None or not value.get_secret_value():
        raise RuntimeError(f"{name} isn't configured for this process")
    return value.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    return Settings()
