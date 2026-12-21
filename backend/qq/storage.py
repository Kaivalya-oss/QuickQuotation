"""Object storage for generated files (quotation PDFs, logos). Write-once: an existing key is never replaced.

The local backend keeps files under STORAGE_DIR; production uses an S3-compatible bucket behind the same calls.
Keys always start with showrooms/<tenant id>/ so each showroom's files stay under its own prefix.
"""
import os
import re
import shutil
import uuid
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from qq.settings import BACKEND_DIR

_KEY = re.compile(r"^showrooms/[0-9a-f-]{36}/[a-z]+/[A-Za-z0-9_.-]+$")


# What may be deleted together: one quotation's PDFs, or everything of one showroom.
_PREFIX = re.compile(r"^showrooms/[0-9a-f-]{36}/(?:quotations/[0-9a-f-]{36}_doc_)?$")


class StorageSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")
    directory: Path = Field(BACKEND_DIR / ".storage", alias="STORAGE_DIR")


def quotation_pdf_key(tenant_id: uuid.UUID, quotation_id: uuid.UUID) -> str:
    return f"showrooms/{tenant_id}/quotations/{quotation_id}_doc_{uuid.uuid4().hex}.pdf"


def quotation_pdf_prefix(tenant_id: uuid.UUID, quotation_id: uuid.UUID) -> str:
    return f"showrooms/{tenant_id}/quotations/{quotation_id}_doc_"


def showroom_prefix(tenant_id: uuid.UUID) -> str:
    return f"showrooms/{tenant_id}/"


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

    def _own(self, key: str, tenant_id: uuid.UUID) -> Path:
        """Keys are read from the showroom's database. A customer who keeps their own database can change what is in
        it, so a key is only followed inside that showroom's files."""
        path = self._path(key)
        if not key.startswith(showroom_prefix(tenant_id)):
            raise PermissionError("That file belongs to another showroom")
        return path

    def get(self, key: str, tenant_id: uuid.UUID) -> bytes:
        return self._own(key, tenant_id).read_bytes()

    def delete(self, key: str, tenant_id: uuid.UUID) -> None:
        self._own(key, tenant_id).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> None:
        if not _PREFIX.match(prefix):
            raise ValueError("Invalid prefix")
        if prefix.endswith("/"):
            if (self.root / prefix).exists():
                shutil.rmtree(self.root / prefix)
            return
        path = self.root / prefix
        for found in path.parent.glob(f"{path.name}*"):
            found.unlink(missing_ok=True)


def object_store() -> LocalObjectStore:
    return LocalObjectStore()
