"""Payment callback and IPN routes against real bookings and the mock gateway."""

import asyncio

import pytest

from backend.crud.bookings import create_booking
from backend.crud.users import create_user
from backend.external_services.mock_payment_service import MockPaymentGateway
from backend.models.bookings import Booking, BookingStatus

PAYMENTS_PREFIX = "/api/v1/payments/pesapal"


@pytest.fixture
def gateway(monkeypatch):
    gateway = MockPaymentGateway()
    monkeypatch.setattr("backend.routers.payments.get_payment_gateway", lambda: gateway)
    return gateway


@pytest.fixture
def user(session):
    return create_user(session, "payer@example.com", "pass")


def add_booking(
    session, user, *, total_price: float, status: str = BookingStatus.CONFIRMED
) -> Booking:
    return create_booking(
        session,
        Booking(
            user_id=user.id,
            flight_order_id="ORDER",
            total_price=total_price,
            status=status,
            amadeus_order_response={},
        ),
    )


def pay(gateway: MockPaymentGateway, booking: Booking) -> str:
    payment = asyncio.run(
        gateway.initiate_payment(
            merchant_reference=f"{booking.id}-1234567890",
            amount=booking.total_price,
            currency="USD",
            description="Flight booking payment",
            callback_url="http://localhost:3000/booking/payment/callback",
            billing_address={},
        )
    )
    return payment.payment_order_id


def notify(client, endpoint: str, *, payment_order_id: str, booking: Booking):
    return client.get(
        f"{PAYMENTS_PREFIX}/{endpoint}",
        params={
            "OrderTrackingId": payment_order_id,
            "OrderMerchantReference": f"{booking.id}-1234567890",
            "OrderNotificationType": "IPNCHANGE",
        },
    )


@pytest.mark.parametrize("endpoint", ["callback", "ipn"])
def test_matching_payment_marks_booking_paid(client, session, gateway, user, endpoint):
    booking = add_booking(session, user, total_price=120.1)

    response = notify(
        client, endpoint, payment_order_id=pay(gateway, booking), booking=booking
    )

    assert response.status_code == 200
    session.refresh(booking)
    assert booking.status == BookingStatus.PAID


@pytest.mark.parametrize("endpoint", ["callback", "ipn"])
def test_payment_for_one_booking_cannot_pay_for_another(
    client, session, gateway, user, endpoint
):
    cheap = add_booking(session, user, total_price=50.0)
    expensive = add_booking(session, user, total_price=5000.0)

    response = notify(
        client, endpoint, payment_order_id=pay(gateway, cheap), booking=expensive
    )

    assert response.json()["status"] in ("error", 500)
    session.refresh(expensive)
    assert expensive.status == BookingStatus.CONFIRMED


@pytest.mark.parametrize("endpoint", ["callback", "ipn"])
def test_failed_status_lookup_does_not_cancel_paid_booking(
    client, session, gateway, user, monkeypatch, endpoint
):
    async def fail_lookup(payment_order_id: str):
        raise TimeoutError("Provider timed out")

    monkeypatch.setattr(gateway, "get_payment_status", fail_lookup)
    booking = add_booking(session, user, total_price=120.1, status=BookingStatus.PAID)

    response = notify(client, endpoint, payment_order_id="track_123", booking=booking)

    assert response.json()["status"] in ("error", 500)
    session.refresh(booking)
    assert booking.status == BookingStatus.PAID
