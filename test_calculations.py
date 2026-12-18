from decimal import Decimal

def test_buyer_and_seller_pnl():
    ounces = Decimal("5")
    open_price = Decimal("40")
    close_price = Decimal("42")
    buyer = (close_price - open_price) * ounces
    seller = -buyer
    assert buyer == Decimal("10")
    assert seller == Decimal("-10")

def test_commission_and_margin():
    ounces = Decimal("5")
    assert ounces * Decimal("5") == Decimal("25")
    assert ounces * Decimal("0.05") == Decimal("0.25")
