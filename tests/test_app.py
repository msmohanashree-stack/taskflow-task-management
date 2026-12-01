"""Run with: python -m unittest discover -s tests -v"""
import os
import tempfile
import unittest
import sqlite3

from app import create_app
from events import EventBroker


class BaseCase(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.app = create_app({"DATABASE": self.db_path, "TESTING": True, "SECRET_KEY": "test"})
        self.client = self.app.test_client()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def register(self, client=None, username="alice", password="secret123"):
        return (client or self.client).post(
            "/api/auth/register", json={"username": username, "password": password}
        )

    def new_task(self, client=None, **overrides):
        payload = {"title": "Write report", "priority": "high", "due_date": "2030-01-31"}
        payload.update(overrides)
        return (client or self.client).post("/api/tasks", json=payload)


class AuthTests(BaseCase):
    def test_register_logs_in_and_first_user_is_admin(self):
        r = self.register()
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["role"], "admin")
        self.assertEqual(self.client.get("/api/auth/me").get_json()["username"], "alice")

    def test_second_user_is_regular_user(self):
        self.register()
        other = self.app.test_client()
        self.assertEqual(self.register(other, "bob").get_json()["role"], "user")

    def test_duplicate_username_rejected_case_insensitive(self):
        self.register()
        r = self.register(self.app.test_client(), "ALICE")
        self.assertEqual(r.status_code, 422)
        self.assertIn("username", r.get_json()["details"])

    def test_weak_credentials_rejected(self):
        r = self.client.post("/api/auth/register", json={"username": "a!", "password": "123"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(set(r.get_json()["details"]), {"username", "password"})

    def test_login_logout_flow(self):
        self.register()
        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        bad = self.client.post("/api/auth/login", json={"username": "alice", "password": "wrong"})
        self.assertEqual(bad.status_code, 401)
        ok = self.client.post("/api/auth/login", json={"username": "alice", "password": "secret123"})
        self.assertEqual(ok.status_code, 200)

    def test_password_is_hashed(self):
        self.register()
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT password_hash FROM users").fetchone()
        finally:
            conn.close()
        self.assertNotIn("secret123", row[0])


class TaskCrudTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.register()

    def test_requires_authentication(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/tasks").status_code, 401)
        self.assertEqual(anon.post("/api/tasks", json={"title": "x"}).status_code, 401)

    def test_create_and_read(self):
        r = self.new_task()
        self.assertEqual(r.status_code, 201)
        task = r.get_json()
        self.assertEqual((task["status"], task["priority"]), ("todo", "high"))
        got = self.client.get(f"/api/tasks/{task['id']}").get_json()
        self.assertEqual(got["title"], "Write report")

    def test_create_validation(self):
        for payload, field in [
            ({"title": "  "}, "title"),
            ({"title": "ok", "priority": "urgent"}, "priority"),
            ({"title": "ok", "status": "nope"}, "status"),
            ({"title": "ok", "due_date": "31-01-2030"}, "due_date"),
            ({"title": "x" * 121}, "title"),
        ]:
            r = self.client.post("/api/tasks", json=payload)
            self.assertEqual(r.status_code, 422, payload)
            self.assertIn(field, r.get_json()["details"])

    def test_non_json_body_rejected(self):
        r = self.client.post("/api/tasks", data="title=x")
        self.assertEqual(r.status_code, 400)

    def test_put_requires_title_patch_does_not(self):
        tid = self.new_task().get_json()["id"]
        self.assertEqual(self.client.put(f"/api/tasks/{tid}", json={"status": "done"}).status_code, 422)
        r = self.client.patch(f"/api/tasks/{tid}", json={"status": "done"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "done")
        self.assertEqual(r.get_json()["title"], "Write report")

    def test_put_updates_and_can_clear_due_date(self):
        tid = self.new_task().get_json()["id"]
        r = self.client.put(f"/api/tasks/{tid}", json={"title": "New", "due_date": None})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.get_json()["due_date"])

    def test_patch_with_no_valid_fields(self):
        tid = self.new_task().get_json()["id"]
        self.assertEqual(self.client.patch(f"/api/tasks/{tid}", json={}).status_code, 422)

    def test_delete(self):
        tid = self.new_task().get_json()["id"]
        self.assertEqual(self.client.delete(f"/api/tasks/{tid}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/tasks/{tid}").status_code, 404)

    def test_filters_and_search(self):
        self.new_task(title="Buy milk", priority="low")
        self.new_task(title="Deploy app", priority="high", description="production release")
        self.assertEqual(len(self.client.get("/api/tasks").get_json()), 2)
        self.assertEqual(len(self.client.get("/api/tasks?priority=low").get_json()), 1)
        self.assertEqual(self.client.get("/api/tasks?q=release").get_json()[0]["title"], "Deploy app")
        self.assertEqual(self.client.get("/api/tasks?status=bad").status_code, 422)

    def test_sorted_by_priority(self):
        self.new_task(title="L", priority="low")
        self.new_task(title="H", priority="high")
        self.assertEqual([t["title"] for t in self.client.get("/api/tasks").get_json()], ["H", "L"])

    def test_stats(self):
        a = self.new_task().get_json()["id"]
        self.new_task()
        self.client.patch(f"/api/tasks/{a}", json={"status": "done"})
        self.assertEqual(
            self.client.get("/api/stats").get_json(),
            {"todo": 1, "in_progress": 0, "done": 1, "total": 2},
        )


class AuthorizationTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.register()  # alice = admin
        self.bob = self.app.test_client()
        self.register(self.bob, "bob")  # bob = user
        self.carol = self.app.test_client()
        self.register(self.carol, "carol")  # carol = user
        self.bob_task = self.new_task(self.bob, title="Bob private").get_json()["id"]

    def test_user_cannot_access_others_tasks(self):
        self.assertEqual(self.carol.get(f"/api/tasks/{self.bob_task}").status_code, 404)
        self.assertEqual(self.carol.patch(f"/api/tasks/{self.bob_task}", json={"status": "done"}).status_code, 404)
        self.assertEqual(self.carol.delete(f"/api/tasks/{self.bob_task}").status_code, 404)
        self.assertEqual(self.carol.get("/api/tasks").get_json(), [])

    def test_regular_user_cannot_use_scope_all(self):
        self.assertEqual(self.carol.get("/api/tasks?scope=all").get_json(), [])

    def test_admin_can_see_all_with_scope(self):
        self.assertEqual(self.client.get("/api/tasks").get_json(), [])
        tasks = self.client.get("/api/tasks?scope=all").get_json()
        self.assertEqual([t["owner"] for t in tasks], ["bob"])

    def test_admin_can_edit_any_task(self):
        r = self.client.patch(f"/api/tasks/{self.bob_task}", json={"status": "done"})
        self.assertEqual(r.status_code, 200)


class RealtimeTests(BaseCase):
    def test_broker_delivers_only_to_owner(self):
        broker = EventBroker()
        q1, q2 = broker.subscribe(1), broker.subscribe(2)
        broker.publish(1, "task", {"id": 5})
        self.assertEqual(q1.get_nowait(), ("task", {"id": 5}))
        self.assertTrue(q2.empty())
        broker.unsubscribe(1, q1)
        self.assertEqual(broker.subscriber_count(1), 0)

    def test_task_changes_publish_events(self):
        self.register()
        uid = self.client.get("/api/auth/me").get_json()["id"]
        q = self.app.extensions["broker"].subscribe(uid)
        tid = self.new_task().get_json()["id"]
        self.client.patch(f"/api/tasks/{tid}", json={"status": "done"})
        self.client.delete(f"/api/tasks/{tid}")
        actions = [q.get_nowait()[1]["action"] for _ in range(3)]
        self.assertEqual(actions, ["created", "updated", "deleted"])


class PageTests(BaseCase):
    def test_index_page_served(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"TaskFlow", r.data)

    def test_unknown_api_route_returns_json_404(self):
        r = self.client.get("/api/nothing")
        self.assertEqual(r.status_code, 404)
        self.assertIn("error", r.get_json())


if __name__ == "__main__":
    unittest.main()
