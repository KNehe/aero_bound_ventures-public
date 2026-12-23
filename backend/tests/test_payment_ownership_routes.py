"""Payment routes must only act on payments for the signed-in user's bookings."""

import asyncio

import pytest

from backend.crud.bookings import create_booking
from backend.crud.users import create_user
from backend.external_services.mock_payment_service import MockPaymentGateway
from backend.models.bookings import Booking
from backend.utils.security import get_current_user

PAYMENTS_PREFIX = "/api/v1/payments/pesapal"


@pytest.fixture
def gateway(monkeypatch):
    gateway = MockPaymentGateway()
    monkeypatch.setattr("backend.routers.payments.get_payment_gateway", lambda: gateway)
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
