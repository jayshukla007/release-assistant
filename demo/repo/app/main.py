from fastapi import FastAPI

from .routers import admin, orders, products

app = FastAPI(title="mini-shop", version="1.0.0")
app.include_router(products.router)
app.include_router(orders.router)
app.include_router(admin.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
