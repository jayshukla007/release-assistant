from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import database
from ..auth import get_current_role
from ..discounts import apply_discount
from ..models import Order, OrderItem
from ..refunds import process_refund

router = APIRouter(prefix="/orders", tags=["orders"])


class OrderRequest(BaseModel):
    user_id: int
    items: dict[int, int]  # product_id -> quantity
    coupon_rate: float = 0.0


@router.post("", status_code=201)
def create_order(req: OrderRequest, role: str = Depends(get_current_role)) -> dict:
    items: list[OrderItem] = []
    subtotal = 0
    for product_id, quantity in req.items.items():
        product = database.PRODUCTS.get(product_id)
        if product is None or product.stock < quantity:
            raise HTTPException(status_code=400, detail=f"product {product_id} unavailable")
        items.append(OrderItem(product_id, quantity, product.price_cents))
        subtotal += product.price_cents * quantity

    order = Order(
        id=database.next_order_id(),
        user_id=req.user_id,
        items=items,
        total_cents=apply_discount(subtotal, req.coupon_rate),
    )
    database.ORDERS[order.id] = order
    return {
        "order_id": order.id,
        "total": order.total_cents / 100,
        "message": "Order placed. Thank you for shopping with mini-shop!",
    }


@router.post("/{order_id}/refund")
def refund_order(order_id: int, amount_cents: int | None = None, role: str = Depends(get_current_role)) -> dict:
    return process_refund(order_id, amount_cents)
