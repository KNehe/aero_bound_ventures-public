"""Payment routes must only act on payments for the signed-in user's bookings."""

import asyncio
from unittest.mock import MagicMock

import pytest

from backend.crud.bookings import create_booking
from backend.crud.users import create_user
from backend.external_services.mock_payment_service import MockPaymentGateway
from backend.models.bookings import Booking, BookingStatus
from backend.utils.security import get_current_user

PAYMENTS_PREFIX = "/api/v1/payments/pesapal"


@pytest.fixture
def gateway(monkeypatch):
    gateway = MockPaymentGateway()
    monkeypatch.setattr("backend.routers.payments.get_payment_gateway", lambda: gateway)
    monkeypatch.setattr("backend.routers.payments.kafka_producer", MagicMock())
    return gateway


@pytest.fixture
def owner(session):
    return create_user(session, "owner@example.com", "pass")


@pytest.fixture
def stranger(session):
    return create_user(session, "stranger@example.com", "pass")


@pytest.fixture
def booking(session, owner):
    return create_booking(
        session,
        Booking(
            user_id=owner.id,
            flight_order_id="ORDER",
            total_price=500.0,
            amadeus_order_response={},
        ),
    )


@pytest.fixture
def payment_order_id(gateway, booking):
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


@pytest.fixture
def paid_booking(client, booking, payment_order_id):
    client.get(
        f"{PAYMENTS_PREFIX}/callback",
        params={
            "OrderTrackingId": payment_order_id,
            "OrderMerchantReference": f"{booking.id}-1234567890",
        },
    )
    return booking


def request_refund(client, booking, *, amount: float = 500.0):
    return client.post(
        f"{PAYMENTS_PREFIX}/refund",
        json={
            "booking_id": str(booking.id),
            "amount": amount,
            "remarks": "Airline cancelled the flight",
        },
    )


def sign_in(client, user) -> None:
    client.app.dependency_overrides[get_current_user] = lambda: user


def test_owner_can_read_payment_status(client, owner, payment_order_id):
    sign_in(client, owner)

    response = client.get(f"{PAYMENTS_PREFIX}/status/{payment_order_id}")

    assert response.status_code == 200
    assert response.json()["amount"] == 500.0


def test_other_users_cannot_read_payment_status(client, stranger, payment_order_id):
    sign_in(client, stranger)

    response = client.get(f"{PAYMENTS_PREFIX}/status/{payment_order_id}")

    assert response.status_code == 404
    assert "confirmation_code" not in response.json()


def test_owner_can_request_one_refund(client, session, owner, paid_booking):
    sign_in(client, owner)

    first = request_refund(client, paid_booking)
    second = request_refund(client, paid_booking)

    assert first.status_code == 200
    assert second.status_code == 409
    session.refresh(paid_booking)
    assert paid_booking.refund_requested_at is not None


def test_cancelling_does_not_allow_a_second_refund(
    client, session, owner, paid_booking
):
    sign_in(client, owner)
    request_refund(client, paid_booking)
    paid_booking.status = BookingStatus.CANCELLED
    session.add(paid_booking)
    session.commit()

    assert request_refund(client, paid_booking).status_code == 409


def test_cancelled_paid_booking_can_be_refunded(client, session, owner, paid_booking):
    paid_booking.status = BookingStatus.CANCELLED
    session.add(paid_booking)
    session.commit()
    sign_in(client, owner)

    assert request_refund(client, paid_booking).status_code == 200


def test_other_users_cannot_refund_a_booking(client, session, stranger, paid_booking):
    sign_in(client, stranger)

    response = request_refund(client, paid_booking)

    assert response.status_code == 404
    session.refresh(paid_booking)
    assert paid_booking.refund_requested_at is None


def test_refund_cannot_exceed_the_payment(client, session, owner, paid_booking):
    sign_in(client, owner)

    response = request_refund(client, paid_booking, amount=99999)

    assert response.status_code == 400
    session.refresh(paid_booking)
    assert paid_booking.refund_requested_at is None


def test_unpaid_booking_cannot_be_refunded(client, owner, gateway, booking):
    sign_in(client, owner)

    assert request_refund(client, booking).status_code == 409
