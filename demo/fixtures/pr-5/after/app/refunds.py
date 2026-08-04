"""Refund processing for orders (SHOP-105)."""

from fastapi import HTTPException

from . import database


def process_refund(order_id: int, amount_cents: int | None = None) -> dict:
    order = database.ORDERS.get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order not found")

    refund = amount_cents if amount_cents is not None else order.total_cents
    if refund <= 0:
        raise HTTPException(status_code=400, detail="refund amount must be positive")

    order.status = "refunded"
    return {"order_id": order_id, "refunded": refund / 100, "status": order.status}
