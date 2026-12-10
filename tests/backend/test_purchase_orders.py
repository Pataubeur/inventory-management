"""
Tests for purchase order API endpoints (POs raised against inventory shortages).
"""
from datetime import date, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def reset_purchase_orders():
    """POs live in an in-memory list shared across the app: empty it around
    each test so tests stay independent of one another."""
    main.purchase_orders.clear()
    yield
    main.purchase_orders.clear()


@pytest.fixture
def po_payload(client):
    """A valid create request for the first backlog item."""
    backlog_item = client.get("/api/backlog").json()[0]
    return {
        "backlog_item_id": backlog_item["id"],
        "supplier_name": "Industrial Supply Co",
        "quantity": backlog_item["quantity_needed"] - backlog_item["quantity_available"],
        "unit_cost": 12.5,
        "expected_delivery_date": (date.today() + timedelta(days=14)).isoformat(),
        "notes": "Expedite if possible",
    }


class TestCreatePurchaseOrder:
    """Test suite for POST /api/purchase-orders."""

    def test_create_purchase_order(self, client, po_payload):
        """Test creating a PO returns it with server-set fields."""
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 201

        po = response.json()
        for key in ("backlog_item_id", "supplier_name", "quantity", "unit_cost",
                    "expected_delivery_date", "notes"):
            assert po[key] == po_payload[key]
        assert po["id"].startswith("PO-")
        assert po["status"] == "pending"
        assert "T" in po["created_date"]

    def test_create_purchase_order_updates_backlog(self, client, po_payload):
        """Test the backlog item reports its PO after creation."""
        po = client.post("/api/purchase-orders", json=po_payload).json()

        backlog = client.get("/api/backlog").json()
        item = next(b for b in backlog if b["id"] == po_payload["backlog_item_id"])
        assert item["has_purchase_order"] is True
        assert item["purchase_order_id"] == po["id"]

        others = [b for b in backlog if b["id"] != po_payload["backlog_item_id"]]
        for other in others:
            assert other["has_purchase_order"] is False
            assert other["purchase_order_id"] is None

    def test_create_duplicate_purchase_order(self, client, po_payload):
        """Test a second PO for the same backlog item is rejected."""
        assert client.post("/api/purchase-orders", json=po_payload).status_code == 201

        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 409
        assert "already exists" in response.json()["detail"]

    def test_create_purchase_order_unknown_backlog_item(self, client, po_payload):
        """Test a PO for a nonexistent backlog item is rejected."""
        po_payload["backlog_item_id"] = "nonexistent-999"
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    @pytest.mark.parametrize("field,value", [
        ("supplier_name", "   "),
        ("quantity", 0),
        ("quantity", -5),
        ("unit_cost", -1),
        ("expected_delivery_date", "12/31/2026"),
        ("expected_delivery_date", "2026-13-01"),
    ])
    def test_create_purchase_order_invalid_fields(self, client, po_payload, field, value):
        """Test invalid field values are rejected with 400 and nothing is stored."""
        po_payload[field] = value
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 400
        assert "detail" in response.json()
        assert main.purchase_orders == []

    def test_create_purchase_order_missing_field(self, client, po_payload):
        """Test a request missing a required field fails validation."""
        del po_payload["supplier_name"]
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 422

    def test_create_purchase_order_without_notes(self, client, po_payload):
        """Test notes are optional."""
        del po_payload["notes"]
        response = client.post("/api/purchase-orders", json=po_payload)
        assert response.status_code == 201
        assert response.json()["notes"] is None

    def test_purchase_order_ids_unique(self, client):
        """Test POs for different backlog items get distinct IDs."""
        backlog = client.get("/api/backlog").json()
        assert len(backlog) >= 2

        ids = set()
        for item in backlog[:2]:
            response = client.post("/api/purchase-orders", json={
                "backlog_item_id": item["id"],
                "supplier_name": "Supplier",
                "quantity": 1,
                "unit_cost": 1.0,
                "expected_delivery_date": "2027-01-15",
            })
            assert response.status_code == 201
            ids.add(response.json()["id"])
        assert len(ids) == 2


class TestGetPurchaseOrder:
    """Test suite for GET /api/purchase-orders/{backlog_item_id}."""

    def test_get_purchase_order_by_backlog_item(self, client, po_payload):
        """Test fetching the PO created for a backlog item."""
        created = client.post("/api/purchase-orders", json=po_payload).json()

        response = client.get(f"/api/purchase-orders/{po_payload['backlog_item_id']}")
        assert response.status_code == 200
        assert response.json() == created

    def test_get_nonexistent_purchase_order(self, client, po_payload):
        """Test a backlog item without a PO returns 404."""
        response = client.get(f"/api/purchase-orders/{po_payload['backlog_item_id']}")
        assert response.status_code == 404
        assert "detail" in response.json()
