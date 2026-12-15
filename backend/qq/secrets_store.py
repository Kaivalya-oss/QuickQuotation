"""Encryption of stored secrets, and the secrets store for database credentials.

The control plane only ever holds references. The local backend keeps each secret as a Fernet-encrypted file under
SECRETS_DIR; a managed secrets manager can replace it behind the same put/get interface.

Two stores with different keys, because different processes may read them:
    local:<uuid>  a showroom's runtime password   SECRETS_MASTER_KEY  (showroom API, jobs, provisioning)
    owner:<uuid>  a showroom's owner password     SECRETS_OWNER_KEY   (provisioning only)
The Platform Admin's MFA secret is encrypted with ADMIN_MFA_KEY (admin API only).
"""
import base64
import hashlib
import os
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from qq.settings import get_settings, required

_KEYS = {"SECRETS_MASTER_KEY": "secrets_master_key", "SECRETS_OWNER_KEY": "secrets_owner_key",
         "ADMIN_MFA_KEY": "admin_mfa_key"}


def _fernet(key: str) -> Fernet:
    raw = required(getattr(get_settings(), _KEYS[key]), key).encode()
    # Accept any key string: derive a 32-byte Fernet key from it.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))


def encrypt_value(plaintext: str, key: str) -> str:
    return _fernet(key).encrypt(plaintext.encode()).decode()


def decrypt_value(ciphertext: str, key: str) -> str:
    try:
        return _fernet(key).decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError(f"Stored secret could not be decrypted (wrong {key}?)") from exc


class LocalSecretStore:
    def __init__(self, prefix: str, key: str, directory: Path):
        self.prefix, self.key, self.directory = prefix, key, directory

    def _path(self, ref: str) -> Path:
        if not ref.startswith(self.prefix):
            raise ValueError(f"Not a {self.prefix} secret reference")
        name = str(uuid.UUID(ref[len(self.prefix):]))  # refuses anything that isn't a UUID: no path tricks
        return self.directory / f"{name}.secret"

    def new_ref(self) -> str:
        return f"{self.prefix}{uuid.uuid4()}"

    def put(self, ref: str, value: str) -> None:
        """Writes once. An existing secret is never overwritten (retries must not rotate passwords)."""
        path = self._path(ref)
        self.directory.mkdir(parents=True, exist_ok=True)
        if path.exists():
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_text(encrypt_value(value, self.key), encoding="utf-8")
        os.replace(tmp, path)

    def exists(self, ref: str) -> bool:
        return self._path(ref).exists()

    def get(self, ref: str) -> str:
        return decrypt_value(self._path(ref).read_text(encoding="utf-8"), self.key)

    def delete(self, ref: str) -> None:
        self._path(ref).unlink(missing_ok=True)


def secret_store() -> LocalSecretStore:
    """Showrooms' runtime passwords."""
    return LocalSecretStore("local:", "SECRETS_MASTER_KEY", Path(get_settings().secrets_dir))


def owner_secret_store() -> LocalSecretStore:
    """Showrooms' owner-role passwords: they can change a showroom's schema and history, so only provisioning has
    the key. The files are in their own folder, so the folder can be mounted for that process alone."""
    return LocalSecretStore("owner:", "SECRETS_OWNER_KEY", Path(get_settings().secrets_dir) / "owner")
