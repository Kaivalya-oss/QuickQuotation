"""Configuration, read from the environment (and backend/.env in development).

Database URLs are assembled from parts so passwords never appear in a URL string in config files.
"""
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    app_env: str = Field("development", alias="APP_ENV")

    # Database server(s). In development one local server plays both roles.
    db_host: str = Field("127.0.0.1", alias="DB_HOST")
    db_port: int = Field(55432, alias="DB_PORT")
    db_sslmode: str = Field("disable", alias="DB_SSLMODE")
    control_db_name: str = Field("qq_control", alias="CONTROL_DB_NAME")
    control_db_user: str = Field("qq_control", alias="CONTROL_DB_USER")
    control_db_password: SecretStr = Field(alias="QQ_DEV_CONTROL_PASSWORD")
    provisioner_db_user: str = Field("qq_provisioner", alias="PROVISIONER_DB_USER")
    provisioner_db_password: SecretStr = Field(alias="QQ_DEV_PROVISIONER_PASSWORD")
    showroom_db_prefix: str = Field("qq_sr_", alias="SHOWROOM_DB_PREFIX")
    cluster_ref: str = Field("local-1", alias="SHOWROOM_CLUSTER_DEFAULT_REF")
    db_nullpool: bool = Field(False, alias="DB_NULLPOOL")

    # Secrets store: "local" encrypts files under secrets_dir with SECRETS_MASTER_KEY.
    secrets_master_key: SecretStr = Field(alias="SECRETS_MASTER_KEY")
    secrets_dir: Path = Field(BACKEND_DIR / ".secrets", alias="SECRETS_DIR")

    # Tokens
    showroom_jwt_key: SecretStr = Field(alias="SHOWROOM_JWT_SIGNING_KEY")
    admin_jwt_key: SecretStr = Field(alias="ADMIN_JWT_SIGNING_KEY")
    access_token_ttl: int = Field(900, alias="ACCESS_TOKEN_TTL_SECONDS")
    refresh_token_ttl: int = Field(30 * 24 * 3600, alias="REFRESH_TOKEN_TTL_SECONDS")
    admin_refresh_token_ttl: int = Field(12 * 3600, alias="ADMIN_REFRESH_TOKEN_TTL_SECONDS")
    mfa_challenge_ttl: int = Field(300, alias="MFA_CHALLENGE_TTL_SECONDS")
    invitation_ttl_hours: int = Field(72, alias="INVITATION_TTL_HOURS")
    expose_invitation_token: bool = Field(False, alias="EXPOSE_INVITATION_TOKEN_IN_RESPONSE")

    # Sign-in throttling
    max_failed_logins: int = Field(5, alias="MAX_FAILED_LOGINS")
    lockout_minutes: int = Field(15, alias="LOCKOUT_MINUTES")

    cors_origins: str = Field("", alias="CORS_ALLOWED_ORIGINS")

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    def control_url(self, database: str | None = None) -> str:
        return self._url(self.control_db_user, self.control_db_password, database or self.control_db_name)

    def provisioner_url(self, database: str = "postgres") -> str:
        return self._url(self.provisioner_db_user, self.provisioner_db_password, database)

    def _url(self, user: str, password: SecretStr, database: str) -> str:
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+asyncpg", username=user, password=password.get_secret_value(),
            host=self.db_host, port=self.db_port, database=database,
        ).render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()
