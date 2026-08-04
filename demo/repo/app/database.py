"""In-memory data store standing in for a real database in this demo service."""

from .models import Order, Product, User

PRODUCTS: dict[int, Product] = {
    1: Product(1, "Mechanical Keyboard", 8900, "electronics", 42),
    2: Product(2, "Laptop Stand", 4500, "accessories", 130),
    3: Product(3, "USB-C Dock", 15900, "electronics", 17),
    4: Product(4, "Desk Mat", 2400, "accessories", 260),
}

USERS: dict[int, User] = {
    1: User(1, "avang", "customer", legacy_id="LGCY-0042"),
    2: User(2, "jrmartin", "admin", legacy_id=None),
}

ORDERS: dict[int, Order] = {}

_next_order_id = 0


def next_order_id() -> int:
    global _next_order_id
    _next_order_id += 1
    return _next_order_id
