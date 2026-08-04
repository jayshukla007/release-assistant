from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_list_products_shape():
    resp = client.get("/products")
    assert resp.status_code == 200
    first = resp.json()[0]
    assert {"id", "name", "price", "category", "in_stock"} <= set(first)


def test_get_product_not_found():
    assert client.get("/products/999").status_code == 404
