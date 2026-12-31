from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Coupon:
    code: str
    kind: str
    value: int
    last_day: date
    min_spend: int = 0
    max_discount: int | None = None


COUPONS = {
    coupon.code: coupon
    for coupon in [
        Coupon("WELCOME10", "percent", 10, date(2027, 12, 31), max_discount=20000),
        Coupon("FLAT150", "flat", 15000, date(2027, 12, 31), min_spend=100000),
        Coupon("MARCH15", "percent", 15, date(2026, 3, 28)),
        Coupon("DIWALI25", "percent", 25, date(2025, 11, 15)),
    ]
}


def find_coupon(code: str | None) -> Coupon | None:
    if not code:
        return None
    return COUPONS.get(code.strip().upper())


def coupon_problem(coupon: Coupon | None, subtotal: int, today: date) -> str | None:
    """Return the reason a coupon can't be used, or None if it is valid."""
    if coupon is None:
        return "We don't recognise that coupon."
    if today > coupon.last_day:
        return "That coupon has expired."
    if subtotal < coupon.min_spend:
        return "Your cart is below the minimum spend for that coupon."
    return None


def discount_for(coupon: Coupon, subtotal: int) -> int:
    if coupon.kind == "flat":
        return min(coupon.value, subtotal)
    discount = subtotal * coupon.value // 100
    if coupon.max_discount is not None:
        discount = min(discount, coupon.max_discount)
    return discount
