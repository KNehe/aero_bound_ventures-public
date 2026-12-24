from uuid import uuid4

import pytest

from backend.application.payments.get_payment_status import (
    GetPaymentStatus,
    InvalidPaymentStatusRequest,
    PaymentNotFound,
    PaymentStatusProviderError,
)
from backend.application.payments.initiate_payment import PaymentBookingRecord
from backend.application.payments.payment_status import PaymentStatusLookupError


USER_ID = uuid4()
BOOKING_ID = uuid4()
REFERENCE = f"{BOOKING_ID}-1234567890"


class StubBookingRepository:
    def __init__(self, *, owner_id=USER_ID):
        self.owner_id = owner_id

    def get_payment_booking(self, booking_id: str) -> PaymentBookingRecord | None:
        if booking_id != str(BOOKING_ID):
            return None
        return PaymentBookingRecord(
            id=BOOKING_ID, user_id=self.owner_id, status="paid", total_price=100.0
        )


def build_use_case(provider, *, owner_id=USER_ID) -> GetPaymentStatus:
    return GetPaymentStatus(
        booking_repository=StubBookingRepository(owner_id=owner_id),
        payment_status_provider=provider,
    )


class StubPaymentStatusProvider:
    def __init__(self, payment_status=None, error: Exception | None = None):
        self.payment_status = payment_status or {}
        self.error = error
        self.calls = []

    async def get_payment_status(self, payment_order_id: str):
        self.calls.append(payment_order_id)
        if self.error:
            raise self.error
        return self.payment_status


@pytest.mark.asyncio
async def test_get_payment_status_maps_provider_response():
    provider = StubPaymentStatusProvider(
        {
            "payment_method": "Visa",
            "amount": 100,
            "created_date": "2026-05-30T10:00:00Z",
            "confirmation_code": "CONFIRM123",
            "payment_status_description": "Completed",
            "description": "Payment completed",
            "message": "Request processed successfully",
            "payment_account": "476173**0010",
            "call_back_url": "https://frontend.com/callback",
            "status_code": 1,
            "merchant_reference": REFERENCE,
            "payment_status_code": "COMPLETED",
            "currency": "USD",
        }
    )
    use_case = build_use_case(provider)

    result = await use_case.execute(user_id=USER_ID, payment_order_id="track_123")

    assert provider.calls == ["track_123"]
    assert result.as_response() == {
        "payment_method": "Visa",
        "amount": 100,
        "created_date": "2026-05-30T10:00:00Z",
        "confirmation_code": "CONFIRM123",
        "payment_status_description": "Completed",
        "description": "Payment completed",
        "message": "Request processed successfully",
        "payment_account": "476173**0010",
        "call_back_url": "https://frontend.com/callback",
        "status_code": 1,
        "merchant_reference": REFERENCE,
        "payment_status_code": "COMPLETED",
        "currency": "USD",
        "error": None,
    }


@pytest.mark.asyncio
async def test_get_payment_status_supplies_schema_safe_defaults():
    provider = StubPaymentStatusProvider({"merchant_reference": REFERENCE})
    use_case = build_use_case(provider)

    result = await use_case.execute(user_id=USER_ID, payment_order_id="track_123")

    assert result.as_response() == {
        "payment_method": "",
        "amount": 0,
        "created_date": "",
        "confirmation_code": "",
        "payment_status_description": "",
        "description": "",
        "message": "",
        "payment_account": "",
        "call_back_url": "",
        "status_code": 0,
        "merchant_reference": REFERENCE,
        "payment_status_code": "",
        "currency": "USD",
        "error": None,
    }


@pytest.mark.asyncio
async def test_get_payment_status_translates_provider_validation_error():
    provider = StubPaymentStatusProvider(
        error=PaymentStatusLookupError("Invalid payment order id")
    )
    use_case = build_use_case(provider)

    with pytest.raises(InvalidPaymentStatusRequest) as exc_info:
        await use_case.execute(user_id=USER_ID, payment_order_id="bad_track")

    assert str(exc_info.value) == "Invalid payment order id"


@pytest.mark.asyncio
async def test_get_payment_status_translates_unexpected_provider_error():
    provider = StubPaymentStatusProvider(error=RuntimeError("Provider unavailable"))
    use_case = build_use_case(provider)

    with pytest.raises(PaymentStatusProviderError) as exc_info:
        await use_case.execute(user_id=USER_ID, payment_order_id="track_123")

    assert str(exc_info.value) == "Provider unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("merchant_reference", "owner_id"),
    [
        pytest.param(REFERENCE, uuid4(), id="another-users-booking"),
        pytest.param(f"{uuid4()}-1234567890", USER_ID, id="unknown-booking"),
        pytest.param("not-a-booking", USER_ID, id="malformed-reference"),
        pytest.param(None, USER_ID, id="missing-reference"),
    ],
)
async def test_get_payment_status_hides_payments_the_user_does_not_own(
    merchant_reference, owner_id
):
    provider = StubPaymentStatusProvider(
        {"status_code": 1, "merchant_reference": merchant_reference}
    )
    use_case = build_use_case(provider, owner_id=owner_id)

    with pytest.raises(PaymentNotFound):
        await use_case.execute(user_id=USER_ID, payment_order_id="track_123")
