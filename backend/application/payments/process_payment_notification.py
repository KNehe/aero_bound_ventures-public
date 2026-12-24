from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from backend.application.payments.payment_status import (
    BookingPaymentUpdate,
    PaymentStatusProvider,
    find_payment_mismatch,
)
from backend.models.bookings import BookingStatus
from backend.utils.log_manager import get_app_logger

logger = get_app_logger(__name__)


@dataclass(frozen=True)
class PaymentNotificationBookingRecord:
    id: UUID
    user_id: UUID
    user_email: str
    pnr: str
    total_price: float


@dataclass(frozen=True)
class ProcessPaymentNotificationCommand:
    payment_order_id: str | None
    merchant_reference: str | None
    notification_type: str | None = None


@dataclass(frozen=True)
class ProcessedPaymentNotification:
    payment_order_id: str
    merchant_reference: str
    status: int
    notification_type: str = "IPNCHANGE"

    def as_response(self) -> dict[str, Any]:
        return {
            "orderNotificationType": self.notification_type,
            "orderTrackingId": self.payment_order_id,
            "orderMerchantReference": self.merchant_reference,
            "status": self.status,
        }


class PaymentNotificationBookingRepository(Protocol):
    def get_payment_notification_booking(
        self, booking_id: str
    ) -> PaymentNotificationBookingRecord | None: ...

    def apply_payment_result(
        self, *, booking_id: UUID, payment_order_id: str, payment_result: str
    ) -> BookingPaymentUpdate: ...


class PaymentNotificationEventPublisher(Protocol):
    def publish_payment_successful(
        self,
        *,
        booking_id: UUID,
        user_id: UUID,
        user_email: str,
        pnr: str,
    ) -> None: ...


class ProcessPaymentNotification:
    def __init__(
        self,
        *,
        booking_repository: PaymentNotificationBookingRepository,
        payment_status_provider: PaymentStatusProvider,
        event_publisher: PaymentNotificationEventPublisher,
    ):
        self.booking_repository = booking_repository
        self.payment_status_provider = payment_status_provider
        self.event_publisher = event_publisher

    async def execute(
        self, command: ProcessPaymentNotificationCommand
    ) -> ProcessedPaymentNotification:
        if not command.payment_order_id or not command.merchant_reference:
            return self._failure_response(command)

        booking = self.booking_repository.get_payment_notification_booking(
            self._extract_booking_id(command.merchant_reference)
        )
        if not booking:
            return self._failure_response(command)

        try:
            payment_status = await self.payment_status_provider.get_payment_status(
                command.payment_order_id
            )
            mismatch = find_payment_mismatch(
                booking_id=booking.id,
                expected_amount=booking.total_price,
                payment_status=payment_status,
            )
            if mismatch:
                logger.warning(
                    "Payment notification not applied: booking_id=%s "
                    "payment_order_id=%r reason=%s",
                    booking.id,
                    command.payment_order_id,
                    mismatch,
                )
                return self._failure_response(command)

            self._apply_payment_status(
                booking=booking,
                payment_status=payment_status,
                payment_order_id=command.payment_order_id,
            )
            return self._success_response(command)
        except Exception:
            # The payment outcome is unknown, so the booking keeps its current status.
            logger.exception(
                "Payment notification failed: booking_id=%s payment_order_id=%r",
                booking.id,
                command.payment_order_id,
            )
            return self._failure_response(command)

    def _apply_payment_status(
        self,
        *,
        booking: PaymentNotificationBookingRecord,
        payment_status: dict[str, Any],
        payment_order_id: str,
    ) -> None:
        status_code = payment_status.get("status_code")

        if status_code == 1:
            update = self.booking_repository.apply_payment_result(
                booking_id=booking.id,
                payment_order_id=payment_order_id,
                payment_result=BookingStatus.PAID,
            )
            if update.changed and update.status == BookingStatus.PAID:
                self.event_publisher.publish_payment_successful(
                    booking_id=booking.id,
                    user_id=booking.user_id,
                    user_email=booking.user_email,
                    pnr=booking.pnr,
                )
            return

        if status_code == 2:
            self.booking_repository.apply_payment_result(
                booking_id=booking.id,
                payment_order_id=payment_order_id,
                payment_result=BookingStatus.FAILED,
            )
            return

        if status_code == 3:
            self.booking_repository.apply_payment_result(
                booking_id=booking.id,
                payment_order_id=payment_order_id,
                payment_result=BookingStatus.REVERSED,
            )
            return

        self.booking_repository.apply_payment_result(
            booking_id=booking.id,
            payment_order_id=payment_order_id,
            payment_result=BookingStatus.PENDING,
        )

    @staticmethod
    def _extract_booking_id(merchant_reference: str) -> str:
        booking_id, separator, suffix = merchant_reference.rpartition("-")
        if separator and suffix.isdigit():
            return booking_id
        return merchant_reference

    @staticmethod
    def _success_response(
        command: ProcessPaymentNotificationCommand,
    ) -> ProcessedPaymentNotification:
        return ProcessedPaymentNotification(
            payment_order_id=command.payment_order_id or "",
            merchant_reference=command.merchant_reference or "",
            status=200,
        )

    @staticmethod
    def _failure_response(
        command: ProcessPaymentNotificationCommand,
    ) -> ProcessedPaymentNotification:
        return ProcessedPaymentNotification(
            payment_order_id=command.payment_order_id or "",
            merchant_reference=command.merchant_reference or "",
            status=500,
        )
