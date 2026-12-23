from typing import Protocol
from uuid import UUID

from backend.application.payments.initiate_payment import PaymentBookingRecord
from backend.application.payments.payment_status import (
    PaymentStatus,
    PaymentStatusLookupError,
    PaymentStatusProvider,
    booking_id_from_reference,
)


class GetPaymentStatusError(Exception):
    pass


class InvalidPaymentStatusRequest(GetPaymentStatusError):
    pass


class PaymentStatusProviderError(GetPaymentStatusError):
    pass


class PaymentNotFound(GetPaymentStatusError):
    pass


class PaymentStatusBookingRepository(Protocol):
    def get_payment_booking(self, booking_id: str) -> PaymentBookingRecord | None: ...


class GetPaymentStatus:
    def __init__(
        self,
        *,
        booking_repository: PaymentStatusBookingRepository,
        payment_status_provider: PaymentStatusProvider,
    ):
        self.booking_repository = booking_repository
        self.payment_status_provider = payment_status_provider

    async def execute(self, *, user_id: UUID, payment_order_id: str) -> PaymentStatus:
        try:
            payment_status = await self.payment_status_provider.get_payment_status(
                payment_order_id
            )
        except PaymentStatusLookupError as exc:
            raise InvalidPaymentStatusRequest(str(exc)) from exc
        except Exception as exc:
            raise PaymentStatusProviderError(str(exc)) from exc

        if not self._belongs_to_user(payment_status.get("merchant_reference"), user_id):
            raise PaymentNotFound("Payment not found")

        return PaymentStatus.from_provider_response(payment_status)

    def _belongs_to_user(self, merchant_reference: str | None, user_id: UUID) -> bool:
        booking_id = booking_id_from_reference(merchant_reference)
        if booking_id is None:
            return False
        booking = self.booking_repository.get_payment_booking(str(booking_id))
        return booking is not None and booking.user_id == user_id
