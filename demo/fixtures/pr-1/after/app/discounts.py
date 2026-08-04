"""Discount rules for orders."""

TIER_THRESHOLD_CENTS = 10_000  # $100 — silver tier
TIER_RATE = 0.10
GOLD_THRESHOLD_CENTS = 25_000  # $250 — gold tier
GOLD_RATE = 0.15


def apply_discount(subtotal_cents: int, coupon_rate: float = 0.0) -> int:
    """Return the payable amount in cents after discounts.

    Business rule: gold tier (15%) at $250 or more, silver tier (10%) at
    $100 or more. Tiers do not stack. Coupon discounts apply to the
    ORIGINAL subtotal and never compound with the tier discount.
    """
    total = float(subtotal_cents)
    if subtotal_cents > GOLD_THRESHOLD_CENTS:
        total -= total * GOLD_RATE
    elif subtotal_cents >= TIER_THRESHOLD_CENTS:
        total -= total * TIER_RATE
    if coupon_rate:
        total -= total * coupon_rate
    return max(0, round(total))
