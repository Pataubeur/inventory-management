"""
Tests for task API endpoints (used by the Tasks modal).
"""


class TestTaskEndpoints:
    """Test suite for /api/tasks."""

    def _create(self, client, **overrides):
        payload = {"title": "Check stock levels", "priority": "high", "dueDate": "2026-12-31", **overrides}
        return client.post("/api/tasks", json=payload)

    def test_get_tasks(self, client):
        """Test listing tasks returns a list."""
        response = client.get("/api/tasks")
        assert response.status_code == 200
        assert isinstance(response.json(), list)

    def test_create_task(self, client):
        """Test creating a task returns it as pending."""
        response = self._create(client)
        assert response.status_code == 201
        task = response.json()
        assert task["id"].startswith("task-")
        assert task["title"] == "Check stock levels"
        assert task["priority"] == "high"
        assert task["dueDate"] == "2026-12-31"
        assert task["status"] == "pending"

    def test_created_task_listed_first(self, client):
        """Test that a new task appears at the top of the list."""
        created = self._create(client).json()
        tasks = client.get("/api/tasks").json()
        assert tasks[0]["id"] == created["id"]

    def test_toggle_task(self, client):
        """Test that PATCH toggles pending <-> completed."""
        task_id = self._create(client).json()["id"]
        first = client.patch(f"/api/tasks/{task_id}")
        assert first.status_code == 200
        assert first.json()["status"] == "completed"
        assert client.patch(f"/api/tasks/{task_id}").json()["status"] == "pending"

    def test_delete_task(self, client):
        """Test that a deleted task is removed and its id is not reused."""
        task_id = self._create(client).json()["id"]
        assert client.delete(f"/api/tasks/{task_id}").status_code == 200
        assert task_id not in {t["id"] for t in client.get("/api/tasks").json()}
        assert self._create(client).json()["id"] != task_id

    def test_missing_task_returns_404(self, client):
        """Test toggle and delete on an unknown id."""
        assert client.patch("/api/tasks/task-999999").status_code == 404
        assert client.delete("/api/tasks/task-999999").status_code == 404

    def test_invalid_task_rejected(self, client):
        """Test validation of title, priority and dueDate."""
        assert self._create(client, title="").status_code == 422
        assert self._create(client, title="   ").status_code == 400
        assert self._create(client, priority="urgent").status_code == 422
        assert client.post("/api/tasks", json={"title": "No date"}).status_code == 422
