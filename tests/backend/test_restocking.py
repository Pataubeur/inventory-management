"""
Tests for restocking API endpoints (recommendations and submitted orders).
"""
from datetime import datetime, timedelta

import pytest

TREND_RANK = {"increasing": 0, "stable": 1, "decreasing": 2}


class TestRestockRecommendations:
    """Test suite for GET /api/restocking/recommendations."""

    def test_recommendations_structure(self, client):
        """Test the response shape and item fields."""
        response = client.get("/api/restocking/recommendations?budget=5000")
        assert response.status_code == 200

        data = response.json()
        for key in ("budget", "max_budget", "total_cost", "remaining_budget", "items"):
            assert key in data
        assert isinstance(data["items"], list)
        assert len(data["items"]) > 0

        for item in data["items"]:
            for key in ("item_sku", "item_name", "trend", "demand_gap", "quantity",
                        "unit_cost", "line_total", "lead_time_days", "partial"):
                assert key in item
            assert isinstance(item["quantity"], int)
            assert 0 < item["quantity"] <= item["demand_gap"]
            assert item["line_total"] == pytest.approx(item["quantity"] * item["unit_cost"], abs=0.01)

    @pytest.mark.parametrize("budget", [0, 50, 1000, 5000, 8000])
    def test_total_within_budget(self, client, budget):
        """Test that recommended spend never exceeds the budget."""
        data = client.get(f"/api/restocking/recommendations?budget={budget}").json()

        assert data["total_cost"] <= budget
        assert data["total_cost"] == pytest.approx(sum(i["line_total"] for i in data["items"]), abs=0.01)
        assert data["remaining_budget"] == pytest.approx(budget - data["total_cost"], abs=0.01)

    def test_zero_budget_returns_no_items(self, client):
        """Test that a zero budget recommends nothing."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0

    def test_full_budget_fills_every_gap(self, client):
        """Test that a budget of max_budget restocks every item with a positive gap."""
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()

        forecasts = client.get("/api/demand").json()
        gap_skus = {f["item_sku"] for f in forecasts if f["forecasted_demand"] > f["current_demand"]}

        assert {i["item_sku"] for i in data["items"]} == gap_skus
        assert all(not i["partial"] and i["quantity"] == i["demand_gap"] for i in data["items"])
        assert data["total_cost"] == pytest.approx(max_budget, abs=0.01)

    def test_items_without_demand_gap_are_excluded(self, client):
        """Test that items with flat or falling demand are never recommended."""
        forecasts = client.get("/api/demand").json()
        no_gap = {f["item_sku"] for f in forecasts if f["forecasted_demand"] <= f["current_demand"]}

        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        assert no_gap.isdisjoint({i["item_sku"] for i in data["items"]})

    def test_priority_order(self, client):
        """Test that items are ordered by trend, then by gap value."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        keys = [(TREND_RANK[i["trend"]], -i["demand_gap"] * i["unit_cost"]) for i in data["items"]]
        assert keys == sorted(keys)

    def test_tight_budget_favors_increasing_trend(self, client):
        """Test that a small budget goes to the top-priority increasing item."""
        data = client.get("/api/restocking/recommendations?budget=100").json()
        assert len(data["items"]) > 0
        assert data["items"][0]["trend"] == "increasing"

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget fails validation."""
        response = client.get("/api/restocking/recommendations?budget=-1")
        assert response.status_code == 422

    def test_missing_budget_rejected(self, client):
        """Test that budget is required."""
        response = client.get("/api/restocking/recommendations")
        assert response.status_code == 422


class TestRestockOrders:
    """Test suite for POST/GET /api/restocking/orders."""

    def _place_recommended_order(self, client, budget=5000):
        recs = client.get(f"/api/restocking/recommendations?budget={budget}").json()
        payload = {
            "budget": budget,
            "items": [{"item_sku": i["item_sku"], "quantity": i["quantity"]} for i in recs["items"]],
        }
        return recs, client.post("/api/restocking/orders", json=payload)

    def test_create_order(self, client):
        """Test submitting a recommended order."""
        recs, response = self._place_recommended_order(client)
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["total_value"] == pytest.approx(recs["total_cost"], abs=0.01)
        assert len(order["items"]) == len(recs["items"])
        # Whole order arrives when its slowest item does
        assert order["lead_time_days"] == max(i["lead_time_days"] for i in recs["items"])

    def test_expected_delivery_matches_lead_time(self, client):
        """Test expected_delivery = submitted_at + lead_time_days."""
        _, response = self._place_recommended_order(client)
        order = response.json()

        submitted = datetime.fromisoformat(order["submitted_at"])
        expected = datetime.fromisoformat(order["expected_delivery"])
        assert expected - submitted == timedelta(days=order["lead_time_days"])

    def test_server_uses_its_own_prices(self, client):
        """Test that line totals come from forecast data."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}
        response = client.post("/api/restocking/orders", json={
            "budget": 10000,
            "items": [{"item_sku": "WDG-001", "quantity": 10}],
        })
        assert response.status_code == 201
        item = response.json()["items"][0]
        assert item["unit_cost"] == forecasts["WDG-001"]["unit_cost"]
        assert item["line_total"] == pytest.approx(10 * forecasts["WDG-001"]["unit_cost"], abs=0.01)

    def test_order_appears_in_list(self, client):
        """Test that a submitted order is listed, newest first."""
        before = len(client.get("/api/restocking/orders").json())
        _, response = self._place_recommended_order(client)
        created = response.json()

        orders = client.get("/api/restocking/orders").json()
        assert len(orders) == before + 1
        assert orders[0]["id"] == created["id"]

    def test_unknown_sku_rejected(self, client):
        """Test that an unknown SKU returns 400."""
        response = client.post("/api/restocking/orders", json={
            "budget": 1000, "items": [{"item_sku": "NOPE-999", "quantity": 1}],
        })
        assert response.status_code == 400
        assert "unknown sku" in response.json()["detail"].lower()

    def test_zero_quantity_rejected(self, client):
        """Test that a non-positive quantity returns 400."""
        response = client.post("/api/restocking/orders", json={
            "budget": 1000, "items": [{"item_sku": "WDG-001", "quantity": 0}],
        })
        assert response.status_code == 400

    def test_empty_order_rejected(self, client):
        """Test that an order with no items returns 400."""
        response = client.post("/api/restocking/orders", json={"budget": 1000, "items": []})
        assert response.status_code == 400

    def test_over_budget_rejected(self, client):
        """Test that an order exceeding the budget returns 400 and is not stored."""
        before = len(client.get("/api/restocking/orders").json())
        response = client.post("/api/restocking/orders", json={
            "budget": 10, "items": [{"item_sku": "WDG-001", "quantity": 100}],
        })
        assert response.status_code == 400
        assert "exceeds budget" in response.json()["detail"].lower()
        assert len(client.get("/api/restocking/orders").json()) == before

    def test_duplicate_sku_rejected(self, client):
        """Test that the same SKU twice in one order returns 400."""
        response = client.post("/api/restocking/orders", json={
            "budget": 10000,
            "items": [{"item_sku": "WDG-001", "quantity": 1}, {"item_sku": "WDG-001", "quantity": 1}],
        })
        assert response.status_code == 400
        assert "duplicate" in response.json()["detail"].lower()

    def test_quantity_above_demand_gap_rejected(self, client):
        """Test that ordering more than the forecast demand gap returns 400."""
        response = client.post("/api/restocking/orders", json={
            "budget": 1e9, "items": [{"item_sku": "WDG-001", "quantity": 100000000}],
        })
        assert response.status_code == 400
        assert "demand gap" in response.json()["detail"].lower()

    def test_item_without_gap_rejected(self, client):
        """Test that an item with falling demand cannot be ordered."""
        response = client.post("/api/restocking/orders", json={
            "budget": 10000, "items": [{"item_sku": "MTR-304", "quantity": 1}],
        })
        assert response.status_code == 400


class TestRestockBudgetBounds:
    """Non-finite or huge budgets must be rejected, not crash."""

    @pytest.mark.parametrize("budget", ["inf", "nan", "1e12"])
    def test_recommendations_reject_bad_budget(self, client, budget):
        response = client.get(f"/api/restocking/recommendations?budget={budget}")
        assert response.status_code == 422

    def test_order_rejects_huge_budget(self, client):
        response = client.post("/api/restocking/orders", json={
            "budget": 1e12, "items": [{"item_sku": "WDG-001", "quantity": 1}],
        })
        assert response.status_code == 422
