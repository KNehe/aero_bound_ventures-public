"""Cancelling through the API, with the real booking repository."""

from unittest.mock import MagicMock

import pytest
from amadeus import ResponseError

from backend.crud.bookings import create_booking
from backend.crud.users import create_user
from backend.models.bookings import Booking, BookingStatus
from backend.utils.security import get_current_user

BOOKINGS_PREFIX = "/api/v1/booking/flight-orders"


@pytest.fixture
def airline(monkeypatch):
    airline = MagicMock()
    monkeypatch.setattr("backend.routers.flights.amadeus_flight_service", airline)
    return airline


@pytest.fixture
def events(monkeypatch):
    events = MagicMock()
    monkeypatch.setattr("backend.routers.flights.kafka_producer", events)
    return events


@pytest.fixture
def owner(client, session):
    owner = create_user(session, "owner@example.com", "pass")
    client.app.dependency_overrides[get_current_user] = lambda: owner
    return owner


@pytest.fixture
def paid_booking(session, owner):
    return create_booking(
        session,
        Booking(
            user_id=owner.id,
            flight_order_id="ORDER",
            status=BookingStatus.PAID,
            total_price=500.0,
            amadeus_order_response={},
            payment_order_id="PAYMENT",
        ),
    )


def test_cancelling_saves_the_booking_as_cancelled(
    client, session, airline, events, paid_booking
):
    response = client.delete(f"{BOOKINGS_PREFIX}/{paid_booking.id}")

    assert response.status_code == 200
    assert response.json()["status"] == BookingStatus.CANCELLED
    airline.cancel_flight_order.assert_called_once_with("ORDER")
    session.refresh(paid_booking)
    assert paid_booking.status == BookingStatus.CANCELLED
    # A refund still needs to know which payment to return.
    assert paid_booking.payment_order_id == "PAYMENT"
    events.send.assert_called_once()


def test_cancelling_leaves_other_bookings_alone(
    client, session, airline, events, owner, paid_booking
):
    other_booking = create_booking(
        session,
        Booking(user_id=owner.id, flight_order_id="OTHER", total_price=200.0),
    )

    response = client.delete(f"{BOOKINGS_PREFIX}/{paid_booking.id}")

    assert response.status_code == 200
    session.refresh(other_booking)
    assert other_booking.status == BookingStatus.CONFIRMED


@pytest.mark.parametrize(
    "airline_error",
    [
        ResponseError(MagicMock(status_code=500, parsed=False)),
        TimeoutError("The airline did not answer"),
    ],
)
def test_booking_is_kept_when_the_airline_does_not_confirm(
    client, session, airline, events, paid_booking, airline_error
):
    airline.cancel_flight_order.side_effect = airline_error

    response = client.delete(f"{BOOKINGS_PREFIX}/{paid_booking.id}")

    assert response.status_code == 502
    session.refresh(paid_booking)
    assert paid_booking.status == BookingStatus.PAID
    events.send.assert_not_called()


def test_cancelling_can_be_retried_after_an_airline_failure(
    client, session, airline, events, paid_booking
):
    airline.cancel_flight_order.side_effect = [TimeoutError, None]

    first = client.delete(f"{BOOKINGS_PREFIX}/{paid_booking.id}")
    second = client.delete(f"{BOOKINGS_PREFIX}/{paid_booking.id}")

    assert (first.status_code, second.status_code) == (502, 200)
    session.refresh(paid_booking)
    assert paid_booking.status == BookingStatus.CANCELLED
    events.send.assert_called_once()
