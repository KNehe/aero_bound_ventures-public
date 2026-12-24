"""Deterministic payment gateway for tests.

Implements the same surface as ``PesapalPaymentGateway`` so the booking use
cases can run without Pesapal credentials.
"""

import uuid
from datetime import datetime, timezone
from typing import Any

from backend.application.payments.initiate_payment import InitiatedPayment


class MockPaymentGateway:
    def __init__(self) -> None:
        self._payments: dict[str, dict[str, Any]] = {}

    def is_configured(self) -> bool:
        return True

    async def initiate_payment(
        self,
        *,
        merchant_reference: str,
        amount: float,
        currency: str,
        description: str,
        callback_url: str,
        billing_address: dict[str, Any],
    ) -> InitiatedPayment:
        order_tracking_id = f"MOCKPAY-{uuid.uuid4().hex[:8].upper()}"
        self._payments[order_tracking_id] = {
            "order_tracking_id": order_tracking_id,
            "merchant_reference": merchant_reference,
            "amount": amount,
            "currency": currency,
            "description": description,
            "billing_address": billing_address,
            "confirmation_code": f"MOCK-CONF-{uuid.uuid4().hex[:8].upper()}",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        redirect_url = (
            f"{callback_url}?OrderTrackingId={order_tracking_id}"
            f"&OrderMerchantReference={merchant_reference}"
        )
        return InitiatedPayment(
            payment_order_id=order_tracking_id,
            merchant_reference=merchant_reference,
            redirect_url=redirect_url,
            status="pending",
        )

    async def get_payment_status(self, payment_order_id: str) -> dict[str, Any]:
        payment = self._payments.get(payment_order_id)
        if payment is None:
            return {
                "status_code": 0,
                "payment_status_description": "Unknown",
                "error": {"message": "Payment not found"},
                "merchant_reference": "",
                "confirmation_code": "",
            }

        # Mock payments are considered completed so the callback flow can be
        # demonstrated end to end without leaving the browser.
        return {
            "payment_method": "MOCK",
            "amount": payment["amount"],
            "created_date": payment["created_at"],
            "confirmation_code": payment["confirmation_code"],
            "payment_status_description": "Completed",
            "description": payment["description"],
            "message": "Mock payment completed",
            "payment_account": payment["billing_address"].get("email_address", ""),
            "call_back_url": "",
            "status_code": 1,
            "merchant_reference": payment["merchant_reference"],
            "payment_status_code": "0",
            "currency": payment["currency"],
            "error": None,
        }

    async def request_refund(
        self,
        *,
        confirmation_code: str,
        amount: float,
        username: str,
        remarks: str,
    ) -> dict[str, Any]:
        return {
            "status": "200",
            "message": (f"Mock refund of {amount} accepted for {confirmation_code}"),
        }
