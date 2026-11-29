"""The showroom's legal identity: validation and reading. Changes go through the Platform Admin."""
import re
import uuid

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from qq.control.models import TenantLegalIdentity

_GSTIN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_checksum_ok(gstin: str) -> bool:
    """The standard GSTIN check character (base-36 weighted sum over the first 14 characters)."""
    total = 0
    for i, ch in enumerate(gstin[:14]):
        product = _CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36] == gstin[14]


class LegalIdentityIn(BaseModel):
    legal_name: str = Field(min_length=2, max_length=200)
    trade_name: str | None = Field(None, max_length=200)
    gstin: str | None = Field(None, min_length=15, max_length=15)
    address_line1: str = Field(min_length=3, max_length=200)
    address_line2: str | None = Field(None, max_length=200)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=100)
    pincode: str = Field(pattern=r"^[1-9][0-9]{5}$")

    @field_validator("gstin")
    @classmethod
    def _gstin(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().upper()
        if not _GSTIN.match(v) or not gstin_checksum_ok(v):
            raise ValueError("Enter a valid 15-character GSTIN")
        return v

    @field_validator("legal_name", "trade_name", "address_line1", "address_line2", "city", "state")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if isinstance(v, str) else v


FIELDS = ("legal_name", "trade_name", "gstin", "address_line1", "address_line2", "city", "state", "pincode")


def identity_dict(row: TenantLegalIdentity | None) -> dict | None:
    if row is None:
        return None
    return {**{f: getattr(row, f) for f in FIELDS}, "verified_at": row.verified_at}


async def legal_identity_of(control: AsyncSession, tenant_id: uuid.UUID) -> dict | None:
    return identity_dict(await control.get(TenantLegalIdentity, tenant_id))


def apply(row: TenantLegalIdentity, data: LegalIdentityIn) -> None:
    for f in FIELDS:
        setattr(row, f, getattr(data, f))
