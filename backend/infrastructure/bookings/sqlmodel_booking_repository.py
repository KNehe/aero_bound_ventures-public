from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlmodel import Session, select, update

from backend.application.bookings.create_flight_order import (
    CreatedFlightBooking,
)
from backend.application.bookings.cancel_booking import (
    BookingCancellationRecord,
)
from backend.application.bookings.get_user_bookings import (
    BookingListItemRecord,
    UserBookingsPage,
)
from backend.application.bookings.get_booking_details import (
    BookingDetailsRecord,
)
from backend.application.bookings.get_seat_map import SeatMapBookingRecord
from backend.application.payments.initiate_payment import PaymentBookingRecord
from backend.application.payments.payment_status import (
    BookingPaymentUpdate,
    resolve_payment_update,
)
from backend.application.payments.process_payment_callback import (
    PaymentCallbackBookingRecord,
)
from backend.application.payments.process_payment_notification import (
    PaymentNotificationBookingRecord,
)
from backend.application.payments.request_payment_refund import RefundBookingRecord
from backend.models.bookings import Booking, BookingStatus
from backend.crud.bookings import get_user_bookings_cursor
from backend.utils.log_manager import get_app_logger

logger = get_app_logger(__name__)


class SqlModelBookingRepository:
    def __init__(self, session: Session):
        self.session = session

    def create_booking(
        self,
        *,
        user_id: UUID,
        flight_order_id: str,
        order_response: dict[str, Any],
        total_price: float,
    ) -> CreatedFlightBooking:
        booking = Booking(
            user_id=user_id,
            flight_order_id=flight_order_id,
            amadeus_order_response=order_response,
            total_price=total_price,
        )

        try:
            self.session.add(booking)
            self.session.commit()
            self.session.refresh(booking)
        except Exception:
            self.session.rollback()
            raise

        return CreatedFlightBooking(
            id=booking.id,
            flight_order_id=booking.flight_order_id,
            status=booking.status,
        )

    def get_user_booking_details(
        self, *, booking_id: UUID, user_id: UUID
    ) -> BookingDetailsRecord | None:
        booking = self.session.exec(
            select(Booking)
            .where(Booking.id == booking_id)
            .where(Booking.user_id == user_id)
        ).first()
        if not booking:
            return None

        return BookingDetailsRecord(
            id=booking.id,
            created_at=booking.created_at,
            status=booking.status,
            amadeus_order_response=booking.amadeus_order_response,
            ticket_url=booking.ticket_url,
        )

    def get_user_booking_to_cancel(
        self, *, booking_id: UUID, user_id: UUID
    ) -> BookingCancellationRecord | None:
        booking = self.session.exec(
            select(Booking)
            .where(Booking.id == booking_id)
            .where(Booking.user_id == user_id)
        ).first()
        if not booking:
            return None

        pnr = None
        if booking.amadeus_order_response:
            associated_records = booking.amadeus_order_response.get(
                "associatedRecords", []
            )
            if associated_records:
                pnr = associated_records[0].get("reference")

        return BookingCancellationRecord(
            id=booking.id,
            user_id=booking.user_id,
            flight_order_id=booking.flight_order_id,
            status=booking.status,
            pnr=pnr,
        )

    def update_booking_status(self, booking_id: UUID, status: str) -> None:
        self.session.exec(
            update(Booking).where(Booking.id == booking_id).values(status=status)
        )
        self.session.commit()

    def get_user_booking_for_seat_map(
        self, *, booking_id: UUID, user_id: UUID
    ) -> SeatMapBookingRecord | None:
        booking = self.session.exec(
            select(Booking)
            .where(Booking.id == booking_id)
            .where(Booking.user_id == user_id)
        ).first()
        if not booking:
            return None

        return SeatMapBookingRecord(
            id=booking.id,
            user_id=booking.user_id,
            flight_order_id=booking.flight_order_id,
        )

    def get_payment_booking(self, booking_id: str) -> PaymentBookingRecord | None:
        booking = self.session.exec(
            select(Booking).where(Booking.id == booking_id)
        ).first()
        if not booking:
            return None

        return PaymentBookingRecord(
            id=booking.id,
            user_id=booking.user_id,
            status=booking.status,
            total_price=booking.total_price,
        )

    def get_payment_callback_booking(
        self, booking_id: str
    ) -> PaymentCallbackBookingRecord | None:
        booking = self.session.exec(
            select(Booking).where(Booking.id == booking_id)
        ).first()
        if not booking:
            return None

        pnr = "N/A"
        if booking.amadeus_order_response:
            associated_records = booking.amadeus_order_response.get(
                "associatedRecords", []
            )
            if associated_records:
                pnr = associated_records[0].get("reference", "N/A")

        return PaymentCallbackBookingRecord(
            id=booking.id,
            user_id=booking.user_id,
            user_email=booking.user.email,
            pnr=pnr,
            total_price=booking.total_price,
        )

    def get_payment_notification_booking(
        self, booking_id: str
    ) -> PaymentNotificationBookingRecord | None:
        booking = self.session.exec(
            select(Booking).where(Booking.id == booking_id)
        ).first()
        if not booking:
            return None

        pnr = "N/A"
        if booking.amadeus_order_response:
            associated_records = booking.amadeus_order_response.get(
                "associatedRecords", []
            )
            if associated_records:
                pnr = associated_records[0].get("reference", "N/A")

        return PaymentNotificationBookingRecord(
            id=booking.id,
            user_id=booking.user_id,
            user_email=booking.user.email,
            pnr=pnr,
            total_price=booking.total_price,
        )

    def get_user_bookings(
        self,
        *,
        user_id: UUID,
        cursor: str | None,
        limit: int,
        include_count: bool,
    ) -> UserBookingsPage:
        bookings, next_cursor, has_more, total_count = get_user_bookings_cursor(
            self.session,
            user_id,
            cursor=cursor,
            limit=limit,
            include_count=include_count,
        )

        items: list[BookingListItemRecord] = []
        for booking in bookings:
            pnr = None
            if booking.amadeus_order_response:
                associated_records = booking.amadeus_order_response.get(
                    "associatedRecords", []
                )
                if associated_records:
                    pnr = associated_records[0].get("reference")

            items.append(
                BookingListItemRecord(
                    id=booking.id,
                    pnr=pnr,
                    status=booking.status,
                    created_at=booking.created_at,
                    ticket_url=booking.ticket_url,
                )
            )

        return UserBookingsPage(
            items=items,
            next_cursor=next_cursor,
            has_more=has_more,
            has_previous=cursor is not None,
            total_count=total_count,
            limit=limit,
        )

    def apply_payment_result(
        self, *, booking_id: UUID, payment_order_id: str, payment_result: str
    ) -> BookingPaymentUpdate:
        # Lock and re-read the row: another payment may have finished since the
        # caller loaded this booking.
        booking = self.session.exec(
            select(Booking)
            .where(Booking.id == booking_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()
        paid_by = booking.payment_order_id
        update = resolve_payment_update(
            booking_status=booking.status,
            paid_by=paid_by,
            payment_order_id=payment_order_id,
            payment_result=payment_result,
        )
        if update.changed:
            booking.status = update.status
            if payment_result == BookingStatus.PAID:
                booking.payment_order_id = payment_order_id
            self.session.add(booking)

        is_second_charge = (
            payment_result == BookingStatus.PAID
            and paid_by is not None
            and paid_by != payment_order_id
            and not update.changed
        )
        if update.status != payment_result or is_second_charge:
            # A completed payment logged here may need to be refunded.
            logger.warning(
                "Payment result did not set the booking status: booking_id=%s status=%s "
                "payment_order_id=%r result=%s",
                booking_id,
                booking.status,
                payment_order_id,
                payment_result,
            )
        self.session.commit()
        return update

    def get_user_booking_to_refund(
        self, *, booking_id: UUID, user_id: UUID
    ) -> RefundBookingRecord | None:
        booking = self.session.exec(
            select(Booking)
            .where(Booking.id == booking_id)
            .where(Booking.user_id == user_id)
        ).first()
        if not booking:
            return None

        return RefundBookingRecord(
            id=booking.id,
            total_price=booking.total_price,
            payment_order_id=booking.payment_order_id,
            refund_requested=booking.refund_requested_at is not None,
        )

    def claim_refund(self, booking_id: UUID) -> bool:
        # One conditional UPDATE, so only one of two simultaneous requests wins.
        result = self.session.exec(
            update(Booking)
            .where(Booking.id == booking_id)
            .where(Booking.refund_requested_at.is_(None))
            .values(refund_requested_at=datetime.now(timezone.utc))
        )
        self.session.commit()
        return result.rowcount == 1

    def release_refund(self, booking_id: UUID) -> None:
        self.session.exec(
            update(Booking)
            .where(Booking.id == booking_id)
            .values(refund_requested_at=None)
        )
        self.session.commit()
