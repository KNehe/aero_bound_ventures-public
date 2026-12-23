from uuid import uuid4

import pytest

from backend.application.payments.request_payment_refund import (
    PaymentRefundCommand,
    PaymentRefundProcessingError,
    PaymentRefundValidationError,
    RefundBookingNotFound,
    RefundBookingRecord,
    RefundNotAllowed,
    RequestPaymentRefund,
)


BOOKING_ID = uuid4()
USER_ID = uuid4()


class StubRefundBookingRepository:
    def __init__(self, *, payment_order_id="track_123", claimable=True):
        self.payment_order_id = payment_order_id
        self.claimable = claimable
        self.claimed = False

    def get_user_booking_to_refund(self, *, booking_id, user_id):
        if (booking_id, user_id) != (BOOKING_ID, USER_ID):
            return None
        return RefundBookingRecord(
            id=BOOKING_ID,
            total_price=100.0,
            payment_order_id=self.payment_order_id,
            refund_requested=self.claimed,
        )

    def claim_refund(self, booking_id) -> bool:
        if not self.claimable or self.claimed:
            return False
        self.claimed = True
        return True

    def release_refund(self, booking_id) -> None:
        self.claimed = False


class StubPaymentStatusProvider:
    def __init__(self, error: Exception | None = None, **overrides):
        self.error = error
        self.payment = {
            "status_code": 1,
            "amount": 100,
            "currency": "USD",
            "merchant_reference": f"{BOOKING_ID}-1234567890",
            "confirmation_code": "CONFIRM123",
            **overrides,
        }

    async def get_payment_status(self, payment_order_id: str):
        if self.error:
            raise self.error
        return self.payment


class StubRefundProvider:
    def __init__(self, response=None, error: Exception | None = None):
        self.response = response or {}
        self.error = error
        self.calls = []

    async def request_refund(
        self,
        *,
        confirmation_code: str,
        amount: float,
        username: str,
        remarks: str,
    ):
        self.calls.append(
            {
                "confirmation_code": confirmation_code,
                "amount": amount,
                "username": username,
                "remarks": remarks,
            }
        )
        if self.error:
            raise self.error
        return self.response


class StubRefundEventPublisher:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.refund_requested = []

    def publish_refund_requested(self, **kwargs) -> None:
        if self.error:
            raise self.error
        self.refund_requested.append(kwargs)


def build_command(*, booking_id=BOOKING_ID, amount=25.5) -> PaymentRefundCommand:
    return PaymentRefundCommand(
        booking_id=booking_id,
        amount=amount,
        remarks="Customer requested itinerary change",
    )


def build_use_case(
    *, refund_provider, refund_event_publisher=None, repository=None, payments=None
) -> RequestPaymentRefund:
    return RequestPaymentRefund(
        booking_repository=repository or StubRefundBookingRepository(),
        payment_status_provider=payments or StubPaymentStatusProvider(),
        refund_provider=refund_provider,
        refund_event_publisher=refund_event_publisher or StubRefundEventPublisher(),
    )


async def request(use_case, *, user_id=USER_ID, **command):
    return await use_case.execute(
        user_id=user_id,
        user_email="traveler@example.com",
        command=build_command(**command),
    )


@pytest.mark.asyncio
async def test_request_payment_refund_requests_provider_and_publishes_event():
    user_id = USER_ID
    provider = StubRefundProvider(
        {
            "status": "200",
            "message": "Refund request submitted",
        }
    )
    publisher = StubRefundEventPublisher()
    use_case = build_use_case(
        refund_provider=provider,
        refund_event_publisher=publisher,
    )

    result = await use_case.execute(
        user_id=user_id,
        user_email="traveler@example.com",
        command=build_command(),
    )

    assert provider.calls == [
        {
            "confirmation_code": "CONFIRM123",
            "amount": 25.5,
            "username": "traveler@example.com",
            "remarks": "Customer requested itinerary change",
        }
    ]
    assert publisher.refund_requested == [
        {
            "confirmation_code": "CONFIRM123",
            "amount": 25.5,
            "remarks": "Customer requested itinerary change",
            "initiated_by": "traveler@example.com",
            "user_id": user_id,
            "provider_status": "200",
            "provider_message": "Refund request submitted",
        }
    ]
    assert result.as_response() == {
        "status": "200",
        "message": "Refund request submitted",
        "confirmation_code": "CONFIRM123",
    }


@pytest.mark.asyncio
async def test_request_payment_refund_preserves_provider_rejection_response():
    provider = StubRefundProvider(
        {
            "status": "500",
            "message": "Refund rejected",
        }
    )
    publisher = StubRefundEventPublisher()
    use_case = build_use_case(
        refund_provider=provider,
        refund_event_publisher=publisher,
    )

    result = await use_case.execute(
        user_id=USER_ID,
        user_email="traveler@example.com",
        command=build_command(),
    )

    assert result.status == "500"
    assert result.message == "Refund rejected"
    assert len(publisher.refund_requested) == 1


@pytest.mark.asyncio
async def test_request_payment_refund_translates_provider_validation_error():
    provider = StubRefundProvider(
        error=PaymentRefundValidationError("Invalid confirmation code")
    )
    use_case = build_use_case(
        refund_provider=provider,
        refund_event_publisher=StubRefundEventPublisher(),
    )

    with pytest.raises(PaymentRefundValidationError) as exc_info:
        await use_case.execute(
            user_id=USER_ID,
            user_email="traveler@example.com",
            command=build_command(),
        )

    assert str(exc_info.value) == "Invalid confirmation code"


@pytest.mark.asyncio
async def test_request_payment_refund_translates_provider_processing_error():
    provider = StubRefundProvider(error=RuntimeError("Provider unavailable"))
    use_case = build_use_case(
        refund_provider=provider,
        refund_event_publisher=StubRefundEventPublisher(),
    )

    with pytest.raises(PaymentRefundProcessingError) as exc_info:
        await use_case.execute(
            user_id=USER_ID,
            user_email="traveler@example.com",
            command=build_command(),
        )

    assert str(exc_info.value) == "Provider unavailable"


@pytest.mark.asyncio
async def test_request_payment_refund_translates_event_publish_error():
    provider = StubRefundProvider(
        {
            "status": "200",
            "message": "Refund request submitted",
        }
    )
    use_case = build_use_case(
        refund_provider=provider,
        refund_event_publisher=StubRefundEventPublisher(
            error=RuntimeError("Kafka unavailable")
        ),
    )

    with pytest.raises(PaymentRefundProcessingError) as exc_info:
        await use_case.execute(
            user_id=USER_ID,
            user_email="traveler@example.com",
            command=build_command(),
        )

    assert str(exc_info.value) == "Kafka unavailable"


ACCEPTED = {"status": "200", "message": "Refund request submitted"}


@pytest.mark.asyncio
async def test_request_payment_refund_rejects_a_booking_the_user_does_not_own():
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(refund_provider=provider)

    with pytest.raises(RefundBookingNotFound):
        await request(use_case, user_id=uuid4())

    assert provider.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("amount", [100.01, 100.001, 0, -5, float("inf"), float("nan")])
async def test_request_payment_refund_rejects_an_amount_outside_the_payment(amount):
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(refund_provider=provider)

    with pytest.raises(PaymentRefundValidationError):
        await request(use_case, amount=amount)

    assert provider.calls == []


@pytest.mark.asyncio
async def test_request_payment_refund_allows_the_full_amount():
    provider = StubRefundProvider(ACCEPTED)

    result = await request(build_use_case(refund_provider=provider), amount=100.0)

    assert result.status == "200"
    assert provider.calls[0]["amount"] == 100.0


@pytest.mark.asyncio
async def test_request_payment_refund_rejects_an_unpaid_booking():
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(
        refund_provider=provider,
        repository=StubRefundBookingRepository(payment_order_id=None),
    )

    with pytest.raises(RefundNotAllowed):
        await request(use_case)

    assert provider.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"status_code": 3}, id="reversed"),
        pytest.param({"confirmation_code": ""}, id="missing-code"),
        pytest.param(
            {"merchant_reference": f"{uuid4()}-1234567890"}, id="other-booking"
        ),
    ],
)
async def test_request_payment_refund_rejects_an_unconfirmed_payment(overrides):
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(
        refund_provider=provider, payments=StubPaymentStatusProvider(**overrides)
    )

    with pytest.raises(RefundNotAllowed):
        await request(use_case)

    assert provider.calls == []


@pytest.mark.asyncio
async def test_request_payment_refund_can_be_retried_after_a_failed_status_lookup():
    repository = StubRefundBookingRepository()
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(
        refund_provider=provider,
        repository=repository,
        payments=StubPaymentStatusProvider(error=TimeoutError("Timed out")),
    )

    with pytest.raises(PaymentRefundProcessingError):
        await request(use_case)

    assert provider.calls == []
    assert repository.claimed is False


@pytest.mark.asyncio
async def test_request_payment_refund_rejects_a_second_request():
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(refund_provider=provider)
    await request(use_case)

    with pytest.raises(RefundNotAllowed):
        await request(use_case)

    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_request_payment_refund_rejects_the_loser_of_simultaneous_requests():
    provider = StubRefundProvider(ACCEPTED)
    use_case = build_use_case(
        refund_provider=provider,
        repository=StubRefundBookingRepository(claimable=False),
    )

    with pytest.raises(RefundNotAllowed):
        await request(use_case)

    assert provider.calls == []


@pytest.mark.asyncio
async def test_request_payment_refund_can_be_retried_after_a_rejection():
    repository = StubRefundBookingRepository()
    provider = StubRefundProvider({"status": "500", "message": "Refund rejected"})

    await request(build_use_case(refund_provider=provider, repository=repository))

    assert repository.claimed is False


@pytest.mark.asyncio
async def test_request_payment_refund_stays_blocked_when_the_outcome_is_unknown():
    repository = StubRefundBookingRepository()
    provider = StubRefundProvider(error=TimeoutError("Timed out"))

    with pytest.raises(PaymentRefundProcessingError):
        await request(build_use_case(refund_provider=provider, repository=repository))

    assert repository.claimed is True
