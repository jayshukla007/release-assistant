from fastapi import APIRouter, HTTPException

from .. import database

router = APIRouter(prefix="/products", tags=["products"])


def serialize(product) -> dict:
    return {
        "id": product.id,
        "name": product.name,
        "price": product.price_cents / 100,
        "category": product.category,
        "in_stock": product.stock > 0,
    }


@router.get("")
def list_products() -> list[dict]:
    return [serialize(p) for p in database.PRODUCTS.values()]


@router.get("/{product_id}")
def get_product(product_id: int) -> dict:
    product = database.PRODUCTS.get(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="product not found")
    return serialize(product)
