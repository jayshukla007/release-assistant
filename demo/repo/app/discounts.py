"""Discount rules for orders."""

TIER_THRESHOLD_CENTS = 10_000  # $100
TIER_RATE = 0.10


def apply_discount(subtotal_cents: int, coupon_rate: float = 0.0) -> int:
    """Return the payable amount in cents after discounts.

    Business rule: orders of $100 or more get the 10% tier discount.
    Coupon discounts apply to the ORIGINAL subtotal and never compound
    with the tier discount.
    """
    discount = 0.0
    if subtotal_cents > TIER_THRESHOLD_CENTS:
        discount += subtotal_cents * TIER_RATE
    if coupon_rate:
        discount += (subtotal_cents - discount) * coupon_rate
    return max(0, round(subtotal_cents - discount))
