import pytest

from backend.application.payments.payment_status import resolve_payment_update
from backend.models.bookings import BookingStatus as S

CASES = [
    # booking status, paid by, result of payment "A", expected status, changed
    pytest.param(S.CONFIRMED, None, S.PAID, S.PAID, True, id="first-payment"),
    pytest.param(S.FAILED, None, S.PAID, S.PAID, True, id="paid-after-failure"),
    pytest.param(S.CONFIRMED, None, S.FAILED, S.FAILED, True, id="first-failure"),
    pytest.param(S.FAILED, None, S.PENDING, S.PENDING, True, id="retry-pending"),
    pytest.param(S.PAID, "A", S.PAID, S.PAID, False, id="same-payment-twice"),
    pytest.param(S.PAID, "B", S.PAID, S.PAID, False, id="second-charge"),
    pytest.param(S.PAID, "B", S.FAILED, S.PAID, False, id="old-failure"),
    pytest.param(S.PAID, "B", S.PENDING, S.PAID, False, id="old-pending"),
    pytest.param(S.PAID, "A", S.REVERSED, S.REVERSED, True, id="own-reversal"),
    pytest.param(S.PAID, "B", S.REVERSED, S.PAID, False, id="other-reversal"),
    pytest.param(S.REVERSED, "A", S.PAID, S.REVERSED, False, id="reversed-replay"),
    pytest.param(S.REVERSED, "B", S.PAID, S.PAID, True, id="paid-after-reversal"),
    pytest.param(S.CANCELLED, "A", S.PAID, S.CANCELLED, False, id="cancelled-replay"),
    pytest.param(S.CANCELLED, None, S.PAID, S.CANCELLED, True, id="late-payment"),
    pytest.param(S.CANCELLED, None, S.FAILED, S.CANCELLED, False, id="late-failure"),
    pytest.param(S.CANCELLED, "A", S.REVERSED, S.CANCELLED, False, id="refunded"),
]


@pytest.mark.parametrize(("status", "paid_by", "result", "expected", "changed"), CASES)
def test_resolve_payment_update(status, paid_by, result, expected, changed):
    update = resolve_payment_update(
        booking_status=status,
        paid_by=paid_by,
        payment_order_id="A",
        payment_result=result,
    )

    assert (update.status, update.changed) == (expected, changed)
