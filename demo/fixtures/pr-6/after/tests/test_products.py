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


def test_search_products_case_insensitive():
    resp = client.get("/products/search", params={"q": "KEYBOARD"})
    assert resp.status_code == 200
    assert [p["name"] for p in resp.json()] == ["Mechanical Keyboard"]


def test_search_products_empty_query_rejected():
    assert client.get("/products/search", params={"q": "   "}).status_code == 422


def test_search_products_limit_clamped():
    resp = client.get("/products/search", params={"q": "a", "limit": 999})
    assert resp.status_code == 200
    assert len(resp.json()) <= 50
