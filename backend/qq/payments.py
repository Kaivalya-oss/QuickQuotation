"""The online payment provider, behind two calls: start an order, and look whether it was paid.

    PAYMENTS_BACKEND=off        no online payments: Owners ask for a plan and the Platform Admin records payments
    PAYMENTS_BACKEND=razorpay   Razorpay Standard Checkout (RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)
    PAYMENTS_BACKEND=test       pretend payments, for development and tests; refused in production

What the browser says about a payment is never believed: the jobs service asks the provider (jobs/payments.py).
That is why the signature Checkout hands to the browser isn't needed, nor a webhook.
"""
from dataclasses import dataclass
from decimal import Decimal

import httpx

from qq.settings import get_settings, required

API = "https://api.razorpay.com/v1"
TIMEOUT = 15


class ProviderError(Exception):
    """The provider couldn't be reached or refused the request. Safe to try again."""


@dataclass(frozen=True)
class Paid:
    payment_id: str


def paise(amount: Decimal) -> int:
    return int((amount * 100).to_integral_exact())


class Razorpay:
    name = "razorpay"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        s = get_settings()
        self.key_id = s.razorpay_key_id
        self._auth = (s.razorpay_key_id, required(s.razorpay_key_secret, "RAZORPAY_KEY_SECRET"))
        self._transport = transport

    async def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            async with httpx.AsyncClient(auth=self._auth, timeout=TIMEOUT, transport=self._transport) as client:
                r = await client.request(method, API + path, json=body)
            if r.status_code >= 400:
                raise ProviderError(f"{method} {path.split('/')[1]}: HTTP {r.status_code}")
            return r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(type(exc).__name__) from exc

    async def create(self, order_id: str, amount: Decimal, currency: str) -> str:
        data = await self._call("POST", "/orders", {"amount": paise(amount), "currency": currency, "receipt": order_id})
        return data["id"]

    async def paid(self, provider_order_id: str, amount: Decimal, currency: str, _payment_id: str | None) -> Paid | None:
        """The payment that settled this order in full, or None. A payment the bank has approved but that hasn't been
        collected yet is collected here, so it doesn't depend on the account's capture setting."""
        items = (await self._call("GET", f"/orders/{provider_order_id}/payments")).get("items", [])
        right = [p for p in items if p.get("order_id") == provider_order_id and p.get("amount") == paise(amount)
                 and p.get("currency") == currency]
        for p in right:
            if p.get("status") == "captured" and not p.get("amount_refunded"):
                return Paid(p["id"])
        for p in right:
            if p.get("status") == "authorized":
                done = await self._call("POST", f"/payments/{p['id']}/capture",
                                        {"amount": paise(amount), "currency": currency})
                if done.get("status") == "captured":
                    return Paid(p["id"])
        return None


class PretendProvider:
    """No money. "Paying" marks the order (showroom/payments.py, only with this provider)."""
    name = "test"
    key_id = None

    async def create(self, order_id: str, amount: Decimal, currency: str) -> str:
        return f"test_order_{order_id}"

    async def paid(self, provider_order_id: str, amount: Decimal, currency: str, payment_id: str | None) -> Paid | None:
        return Paid(payment_id) if payment_id else None


def provider():
    """The configured provider, or None when online payments are off."""
    backend = get_settings().payments_backend
    return {"razorpay": Razorpay, "test": PretendProvider}[backend]() if backend != "off" else None
