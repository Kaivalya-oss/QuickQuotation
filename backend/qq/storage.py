"""Object storage for generated files (quotation PDFs, logos). Write-once: an existing key is never replaced.

The local backend keeps files under STORAGE_DIR; production uses an S3-compatible bucket behind the same calls.
Keys always start with showrooms/<tenant id>/ so each showroom's files stay under its own prefix.
"""
import os
import re
import uuid
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from qq.settings import BACKEND_DIR

_KEY = re.compile(r"^showrooms/[0-9a-f-]{36}/[a-z]+/[A-Za-z0-9_.-]+$")


class StorageSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")
    directory: Path = Field(BACKEND_DIR / ".storage", alias="STORAGE_DIR")


def quotation_pdf_key(tenant_id: uuid.UUID, quotation_id: uuid.UUID) -> str:
    return f"showrooms/{tenant_id}/quotations/{quotation_id}_doc_{uuid.uuid4().hex}.pdf"


class LocalObjectStore:
    def __init__(self, directory: Path | None = None):
        self.root = Path(directory or StorageSettings().directory)

    def _path(self, key: str) -> Path:
        if not _KEY.match(key):
            raise ValueError("Invalid object key")
        return self.root / key

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        if path.exists():
            raise FileExistsError(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)


def object_store() -> LocalObjectStore:
    return LocalObjectStore()
