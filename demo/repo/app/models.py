from dataclasses import dataclass, field


@dataclass
class Product:
    id: int
    name: str
    price_cents: int
    category: str
    stock: int


@dataclass
class User:
    id: int
    username: str
    role: str  # "customer" | "admin"
    legacy_id: str | None = None  # identifier carried over from the pre-2022 import system


@dataclass
class OrderItem:
    product_id: int
    quantity: int
    unit_price_cents: int


@dataclass
class Order:
    id: int
    user_id: int
    items: list[OrderItem] = field(default_factory=list)
    status: str = "pending"  # pending | paid | shipped | cancelled
    total_cents: int = 0
