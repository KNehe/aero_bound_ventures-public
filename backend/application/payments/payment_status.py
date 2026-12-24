import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from uuid import UUID

from backend.models.bookings import BookingStatus

PAYMENT_COMPLETED = 1
PAYMENT_CURRENCY = "USD"


@dataclass(frozen=True)
class PaymentStatus:
    payment_method: str
    amount: float
    created_date: str
    confirmation_code: str
    payment_status_description: str
    description: str
    message: str
    payment_account: str
    call_back_url: str
    status_code: int
    merchant_reference: str
    payment_status_code: str
    currency: str
    error: dict[str, Any] | None = None

    @classmethod
    def from_provider_response(cls, data: dict[str, Any]) -> "PaymentStatus":
        return cls(
            payment_method=data.get("payment_method", ""),
            amount=data.get("amount", 0),
            created_date=data.get("created_date", ""),
            confirmation_code=data.get("confirmation_code", ""),
            payment_status_description=data.get("payment_status_description", ""),
            description=data.get("description", ""),
            message=data.get("message", ""),
            payment_account=data.get("payment_account", ""),
            call_back_url=data.get("call_back_url", ""),
            status_code=data.get("status_code", 0),
            merchant_reference=data.get("merchant_reference", ""),
            payment_status_code=data.get("payment_status_code", ""),
            currency=data.get("currency", "USD"),
            error=data.get("error"),
        )

    def as_response(self) -> dict[str, Any]:
        return {
            "payment_method": self.payment_method,
            "amount": self.amount,
            "created_date": self.created_date,
            "confirmation_code": self.confirmation_code,
            "payment_status_description": self.payment_status_description,
            "description": self.description,
            "message": self.message,
            "payment_account": self.payment_account,
            "call_back_url": self.call_back_url,
            "status_code": self.status_code,
            "merchant_reference": self.merchant_reference,
            "payment_status_code": self.payment_status_code,
            "currency": self.currency,
            "error": self.error,
        }


@dataclass(frozen=True)
class BookingPaymentUpdate:
    """The booking's status after a payment result, and whether it changed."""

    status: str
    changed: bool


def resolve_payment_update(
    *,
    booking_status: str,
    paid_by: str | None,
    payment_order_id: str,
    payment_result: str,
) -> BookingPaymentUpdate:
    """Decide what one payment's result does to a booking.

    A booking can have several payment attempts, and their results can arrive late,
    twice or out of order. ``paid_by`` is the payment that already paid for it.
    """
    unchanged = BookingPaymentUpdate(status=booking_status, changed=False)

    if payment_result == BookingStatus.PAID:
        if paid_by and booking_status != BookingStatus.REVERSED:
            return unchanged
        if paid_by == payment_order_id:
            return unchanged
        if booking_status == BookingStatus.CANCELLED:
            # Record the payment so it can be refunded, but keep it cancelled.
            return BookingPaymentUpdate(status=booking_status, changed=True)
        return BookingPaymentUpdate(status=BookingStatus.PAID, changed=True)

    if booking_status == BookingStatus.CANCELLED:
        return unchanged
    if payment_result == BookingStatus.REVERSED:
        if paid_by and paid_by != payment_order_id:
            return unchanged
    elif paid_by or booking_status == BookingStatus.PAID:
        return unchanged

    return BookingPaymentUpdate(status=payment_result, changed=True)


def booking_id_from_reference(merchant_reference: Any) -> UUID | None:
    """Return the booking a provider's merchant reference names, if it names one."""
    # The Pesapal client appends "-<timestamp>" to keep each request ID unique.
    match = re.fullmatch(r"([0-9a-fA-F-]{36})(-[0-9]+)?", str(merchant_reference or ""))
    if not match:
        return None
    try:
        return UUID(match.group(1))
    except ValueError:
        return None


def find_payment_mismatch(
    *,
    booking_id: UUID,
    expected_amount: float,
    payment_status: dict[str, Any],
) -> str | None:
    """Return why a provider payment does not belong to a booking, if it does not.

    Callback and IPN query parameters are untrusted, so the provider's own record
    must name the booking before its status is applied. A completed payment must
    also cover the stored booking total.
    """
    if (
        booking_id_from_reference(payment_status.get("merchant_reference"))
        != booking_id
    ):
        return "merchant reference does not match the booking"

    if payment_status.get("status_code") != PAYMENT_COMPLETED:
        return None

    currency = str(payment_status.get("currency") or "").strip().upper()
    if currency != PAYMENT_CURRENCY:
        return f"currency is not {PAYMENT_CURRENCY}"

    paid_amount = to_cents(payment_status.get("amount"))
    if paid_amount is None or paid_amount != to_cents(expected_amount):
        return "amount does not match the booking total"

    return None


def to_cents(amount: Any) -> Decimal | None:
    try:
        return Decimal(str(amount)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


class PaymentStatusLookupError(Exception):
    pass


class PaymentStatusProvider(Protocol):
    async def get_payment_status(self, payment_order_id: str) -> dict[str, Any]: ...
