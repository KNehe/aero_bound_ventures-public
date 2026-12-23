from uuid import uuid4

import pytest

from backend.application.payments.payment_status import resolve_payment_update
from backend.application.payments.process_payment_notification import (
    PaymentNotificationBookingRecord,
    ProcessPaymentNotification,
    ProcessPaymentNotificationCommand,
)
from backend.models.bookings import BookingStatus


DEFAULT_BOOKING = object()


class StubPaymentNotificationBookingRepository:
    def __init__(self, booking: PaymentNotificationBookingRecord | None):
        self.booking = booking
        self.lookup_calls = []
        self.status_updates = []
        self.booking_status = BookingStatus.CONFIRMED
        self.paid_by = None

    def get_payment_notification_booking(
        self, booking_id: str
    ) -> PaymentNotificationBookingRecord | None:
        self.lookup_calls.append(booking_id)
        return self.booking

    def apply_payment_result(self, *, booking_id, payment_order_id, payment_result):
        update = resolve_payment_update(
            booking_status=self.booking_status,
            paid_by=self.paid_by,
            payment_order_id=payment_order_id,
            payment_result=payment_result,
        )
        if update.changed:
            self.status_updates.append(
                {"booking_id": booking_id, "status": update.status}
            )
        return update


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


class StubPaymentEventPublisher:
    def __init__(self):
        self.successful = []

    def publish_payment_successful(self, **kwargs) -> None:
        self.successful.append(kwargs)


def build_booking() -> PaymentNotificationBookingRecord:
    return PaymentNotificationBookingRecord(
        id=uuid4(),
        user_id=uuid4(),
        user_email="traveler@example.com",
        pnr="ABC123",
        total_price=100.0,
    )


def build_use_case(
    *,
    booking=DEFAULT_BOOKING,
    payment_status=None,
    error: Exception | None = None,
):
    repository = StubPaymentNotificationBookingRepository(
        build_booking() if booking is DEFAULT_BOOKING else booking
    )
    provider = StubPaymentStatusProvider(payment_status, error)
    publisher = StubPaymentEventPublisher()
    if booking is not None and payment_status is not None:
        payment_status.setdefault(
            "merchant_reference", f"{repository.booking.id}-1234567890"
        )
    use_case = ProcessPaymentNotification(
        booking_repository=repository,
        payment_status_provider=provider,
        event_publisher=publisher,
    )
    return use_case, repository, provider, publisher


def build_command(reference: str | None = "booking-id-1234567890"):
    return ProcessPaymentNotificationCommand(
        payment_order_id="track_123",
        merchant_reference=reference,
        notification_type="IPNCHANGE",
    )


@pytest.mark.asyncio
async def test_process_payment_notification_marks_success_and_publishes_event():
    booking = build_booking()
    use_case, repository, provider, publisher = build_use_case(
        booking=booking,
        payment_status={"status_code": 1, "amount": 100, "currency": "USD"},
    )

    result = await use_case.execute(build_command())

    assert result.as_response() == {
        "orderNotificationType": "IPNCHANGE",
        "orderTrackingId": "track_123",
        "orderMerchantReference": "booking-id-1234567890",
        "status": 200,
    }
    assert repository.lookup_calls == ["booking-id"]
    assert provider.calls == ["track_123"]
    assert repository.status_updates == [
        {
            "booking_id": booking.id,
            "status": BookingStatus.PAID,
        }
    ]
    assert publisher.successful == [
        {
            "booking_id": booking.id,
            "user_id": booking.user_id,
            "user_email": booking.user_email,
            "pnr": booking.pnr,
        }
    ]


@pytest.mark.asyncio
async def test_process_payment_notification_marks_failed_without_event():
    booking = build_booking()
    use_case, repository, _provider, publisher = build_use_case(
        booking=booking,
        payment_status={"status_code": 2},
    )

    result = await use_case.execute(build_command())

    assert result.status == 200
    assert repository.status_updates == [
        {"booking_id": booking.id, "status": BookingStatus.FAILED}
    ]
    assert publisher.successful == []


@pytest.mark.asyncio
async def test_process_payment_notification_marks_reversed_without_event():
    booking = build_booking()
    use_case, repository, _provider, publisher = build_use_case(
        booking=booking,
        payment_status={"status_code": 3},
    )

    result = await use_case.execute(build_command())

    assert result.status == 200
    assert repository.status_updates == [
        {"booking_id": booking.id, "status": BookingStatus.REVERSED}
    ]
    assert publisher.successful == []


@pytest.mark.asyncio
async def test_process_payment_notification_marks_unknown_status_pending():
    booking = build_booking()
    use_case, repository, _provider, publisher = build_use_case(
        booking=booking,
        payment_status={"status_code": 0},
    )

    result = await use_case.execute(build_command())

    assert result.status == 200
    assert repository.status_updates == [
        {"booking_id": booking.id, "status": BookingStatus.PENDING}
    ]
    assert publisher.successful == []


@pytest.mark.asyncio
async def test_process_payment_notification_rejects_missing_required_parameters():
    use_case, repository, provider, publisher = build_use_case()

    result = await use_case.execute(
        ProcessPaymentNotificationCommand(
            payment_order_id=None,
            merchant_reference=None,
            notification_type=None,
        )
    )

    assert result.as_response() == {
        "orderNotificationType": "IPNCHANGE",
        "orderTrackingId": "",
        "orderMerchantReference": "",
        "status": 500,
    }
    assert repository.lookup_calls == []
    assert provider.calls == []
    assert publisher.successful == []


@pytest.mark.asyncio
async def test_process_payment_notification_returns_failure_when_booking_not_found():
    use_case, repository, provider, publisher = build_use_case(booking=None)

    result = await use_case.execute(build_command("missing-booking-1234567890"))

    assert result.as_response() == {
        "orderNotificationType": "IPNCHANGE",
        "orderTrackingId": "track_123",
        "orderMerchantReference": "missing-booking-1234567890",
        "status": 500,
    }
    assert repository.lookup_calls == ["missing-booking"]
    assert provider.calls == []
    assert publisher.successful == []


@pytest.mark.asyncio
async def test_process_payment_notification_keeps_booking_status_on_processing_error():
    booking = build_booking()
    use_case, repository, _provider, publisher = build_use_case(
        booking=booking,
        error=RuntimeError("Provider unavailable"),
    )

    result = await use_case.execute(build_command())

    assert result.status == 500
    assert repository.status_updates == []
    assert publisher.successful == []


@pytest.mark.asyncio
async def test_process_payment_notification_keeps_plain_uuid_reference_intact():
    booking = build_booking()
    reference = str(booking.id)
    use_case, repository, _provider, _publisher = build_use_case(
        booking=booking,
        payment_status={"status_code": 1, "amount": 100, "currency": "USD"},
    )

    result = await use_case.execute(build_command(reference))

    assert result.status == 200
    assert repository.lookup_calls == [reference]


MISMATCHED_PAYMENTS = [
    pytest.param({"merchant_reference": f"{uuid4()}-1234567890"}, id="other-booking"),
    pytest.param({"merchant_reference": None}, id="missing-reference"),
    pytest.param({"amount": 99.99}, id="underpaid"),
    pytest.param({"amount": None}, id="missing-amount"),
    pytest.param({"amount": "NaN"}, id="nan-amount"),
    pytest.param({"currency": "KES"}, id="other-currency"),
    pytest.param({"currency": None}, id="missing-currency"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides", MISMATCHED_PAYMENTS)
async def test_process_payment_notification_ignores_completed_payment_not_matching_booking(
    overrides,
):
    use_case, repository, _provider, publisher = build_use_case(
        payment_status={
            "status_code": 1,
            "amount": 100,
            "currency": "USD",
            **overrides,
        },
    )

    result = await use_case.execute(build_command())

    assert result.status == 500
    assert repository.status_updates == []
    assert publisher.successful == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [0, 2, 3])
async def test_process_payment_notification_ignores_other_bookings_unsuccessful_payment(
    status_code,
):
    use_case, repository, _provider, publisher = build_use_case(
        payment_status={
            "status_code": status_code,
            "merchant_reference": f"{uuid4()}-1234567890",
        },
    )

    result = await use_case.execute(build_command())

    assert result.status == 500
    assert repository.status_updates == []
    assert publisher.successful == []
