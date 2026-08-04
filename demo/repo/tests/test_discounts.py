from app.discounts import apply_discount


def test_no_discount_below_threshold():
    assert apply_discount(9_999) == 9_999


def test_tier_discount_at_threshold():
    assert apply_discount(10_000) == 9_000


def test_coupon_applies_to_original_subtotal():
    # $200 order: 10% tier + 5% coupon = 15% off the original subtotal
    assert apply_discount(20_000, coupon_rate=0.05) == 17_000
