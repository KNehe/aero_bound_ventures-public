from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from backend.application.payments.payment_status import (
    PAYMENT_COMPLETED,
    PaymentStatusProvider,
    find_payment_mismatch,
    to_cents,
)
from backend.utils.log_manager import get_app_logger

logger = get_app_logger(__name__)

REFUND_REJECTED = "500"


@dataclass(frozen=True)
class RefundBookingRecord:
    id: UUID
    total_price: float
    payment_order_id: str | None
    refund_requested: bool


@dataclass(frozen=True)
class PaymentRefundCommand:
    booking_id: UUID
    amount: float
    remarks: str


@dataclass(frozen=True)
class RequestedPaymentRefund:
    status: str
    message: str
    confirmation_code: str

    def as_response(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "confirmation_code": self.confirmation_code,
        }


class RequestPaymentRefundError(Exception):
    pass


class PaymentRefundValidationError(RequestPaymentRefundError):
    pass


class PaymentRefundProcessingError(RequestPaymentRefundError):
    pass


class RefundBookingNotFound(RequestPaymentRefundError):
    pass


class RefundNotAllowed(RequestPaymentRefundError):
    pass


class RefundBookingRepository(Protocol):
    def get_user_booking_to_refund(
        self, *, booking_id: UUID, user_id: UUID
    ) -> RefundBookingRecord | None: ...

    def claim_refund(self, booking_id: UUID) -> bool: ...

    def release_refund(self, booking_id: UUID) -> None: ...


class PaymentRefundProvider(Protocol):
    async def request_refund(
        self,
        *,
        confirmation_code: str,
        amount: float,
        username: str,
        remarks: str,
    ) -> dict[str, Any]: ...


class PaymentRefundEventPublisher(Protocol):
    def publish_refund_requested(
        self,
        *,
        confirmation_code: str,
        amount: float,
        remarks: str,
        initiated_by: str,
        user_id: UUID,
        provider_status: str | None,
        provider_message: str | None,
    ) -> None: ...


class RequestPaymentRefund:
    def __init__(
        self,
        *,
        booking_repository: RefundBookingRepository,
        payment_status_provider: PaymentStatusProvider,
        refund_provider: PaymentRefundProvider,
        refund_event_publisher: PaymentRefundEventPublisher,
    ):
        self.booking_repository = booking_repository
        self.payment_status_provider = payment_status_provider
        self.refund_provider = refund_provider
        self.refund_event_publisher = refund_event_publisher

    async def execute(
        self,
        *,
        user_id: UUID,
        user_email: str,
        command: PaymentRefundCommand,
    ) -> RequestedPaymentRefund:
        booking = self.booking_repository.get_user_booking_to_refund(
            booking_id=command.booking_id, user_id=user_id
        )
        if not booking:
            raise RefundBookingNotFound("Booking not found")
        if booking.refund_requested:
            raise RefundNotAllowed("A refund was already requested for this booking")
        if not booking.payment_order_id:
            raise RefundNotAllowed("This booking has no completed payment to refund")

        confirmation_code = await self._confirmation_code(
            booking=booking,
            payment_order_id=booking.payment_order_id,
            amount=command.amount,
        )

        if not self.booking_repository.claim_refund(booking.id):
            raise RefundNotAllowed("A refund was already requested for this booking")

        try:
            provider_response = await self._request_refund_from_provider(
                user_email=user_email,
                confirmation_code=confirmation_code,
                command=command,
            )
        except RequestPaymentRefundError:
            # The provider may have accepted the refund, so the claim stays in place.
            logger.exception(
                "Refund outcome unknown, further requests blocked: booking_id=%s",
                booking.id,
            )
            raise

        if str(provider_response.get("status")) == REFUND_REJECTED:
            self.booking_repository.release_refund(booking.id)

        try:
            self.refund_event_publisher.publish_refund_requested(
                confirmation_code=confirmation_code,
                amount=command.amount,
                remarks=command.remarks,
                initiated_by=user_email,
                user_id=user_id,
                provider_status=provider_response.get("status"),
                provider_message=provider_response.get("message"),
            )
        except Exception as exc:
            raise PaymentRefundProcessingError(str(exc)) from exc

        return RequestedPaymentRefund(
            status=provider_response.get("status", ""),
            message=provider_response.get("message", "Unknown response from provider"),
            confirmation_code=confirmation_code,
        )

    async def _confirmation_code(
        self,
        *,
        booking: RefundBookingRecord,
        payment_order_id: str,
        amount: float,
    ) -> str:
        """Return the code for the booking's payment if it covers the refund."""
        try:
            payment = await self.payment_status_provider.get_payment_status(
                payment_order_id
            )
        except Exception as exc:
            raise PaymentRefundProcessingError(str(exc)) from exc

        mismatch = find_payment_mismatch(
            booking_id=booking.id,
            expected_amount=booking.total_price,
            payment_status=payment,
        )
        confirmation_code = payment.get("confirmation_code")
        if (
            mismatch
            or payment.get("status_code") != PAYMENT_COMPLETED
            or not confirmation_code
        ):
            raise RefundNotAllowed("This booking has no completed payment to refund")

        refund_amount = Decimal(str(amount))
        paid_amount = to_cents(payment.get("amount"))
        if not refund_amount.is_finite() or not 0 < refund_amount <= paid_amount:
            raise PaymentRefundValidationError(
                "Refund amount must be more than 0 and no more than the amount paid"
            )
        return confirmation_code

    async def _request_refund_from_provider(
        self,
        *,
        user_email: str,
        confirmation_code: str,
        command: PaymentRefundCommand,
    ) -> dict[str, Any]:
        try:
            return await self.refund_provider.request_refund(
                confirmation_code=confirmation_code,
                amount=command.amount,
                username=user_email,
                remarks=command.remarks,
            )
        except PaymentRefundValidationError:
            raise
        except Exception as exc:
            raise PaymentRefundProcessingError(str(exc)) from exc
