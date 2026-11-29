"""Encryption of stored secrets, and the secrets store for database credentials.

The control plane only ever holds references ("local:<uuid>"). In development the "local" backend keeps each
secret as a Fernet-encrypted file under SECRETS_DIR; production swaps in a managed secrets manager behind the
same put/get interface.
"""
import base64
import hashlib
import os
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from qq.settings import get_settings


def _fernet() -> Fernet:
    raw = get_settings().secrets_master_key.get_secret_value().encode()
    # Accept any master key string: derive a 32-byte Fernet key from it.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))


def encrypt_value(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_value(ciphertext: str) -> str:
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError("Stored secret could not be decrypted (wrong SECRETS_MASTER_KEY?)") from exc


class LocalSecretStore:
    prefix = "local:"

    def __init__(self, directory: Path | None = None):
        self.directory = Path(directory or get_settings().secrets_dir)

    def _path(self, ref: str) -> Path:
        if not ref.startswith(self.prefix):
            raise ValueError("Not a local secret reference")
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
        tmp.write_text(encrypt_value(value), encoding="utf-8")
        os.replace(tmp, path)

    def exists(self, ref: str) -> bool:
        return self._path(ref).exists()

    def get(self, ref: str) -> str:
        return decrypt_value(self._path(ref).read_text(encoding="utf-8"))

    def delete(self, ref: str) -> None:
        self._path(ref).unlink(missing_ok=True)


def secret_store() -> LocalSecretStore:
    return LocalSecretStore()
