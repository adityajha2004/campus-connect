import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../scripts/local_runtime")))
import server  # noqa: E402

COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"
CAT_PROG = "22222222-2222-4222-8222-222222222204"


class TestIntegrationWorkflowV3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        server.init_db(self.tmp.name)
        self.client = TestClient(server.app)
        admin_tok = self.client.post("/api/v1/auth/login", json={"email": "admin@campusconnect.demo", "password": "AdminDemo123!"}).json()["token"]
        self.admin_hdr = {"Authorization": f"Bearer {admin_tok}"}
        self.invite = self.client.post("/api/v1/admin/invitations", json={"maxUses": 20, "expiresInHours": 24}, headers=self.admin_hdr).json()["code"]

    def tearDown(self):
        for ext in ("", "-wal", "-shm"):
            p = self.tmp.name + ext
            if os.path.exists(p):
                os.remove(p)

    def _register_and_verify(self, email, name, skills=None):
        r = self.client.post("/api/v1/auth/register", json={
            "email": email, "password": "Password123!", "displayName": name,
            "collegeId": COLLEGE_1, "inviteCode": self.invite,
            "skills": skills or ["python", "calculus"], "categoryIds": [CAT_TUTORING],
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        hdr = {"Authorization": f"Bearer {data['token']}"}
        v = self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        self.assertEqual(v.status_code, 200)
        return data["userId"], hdr

    def test_full_marketplace_edit_category_validation_and_expiry(self):
        uid_a, hdr_a = self._register_and_verify("studenta@nit-demo.edu.in", "Student A")
        uid_b, hdr_b = self._register_and_verify("studentb@nit-demo.edu.in", "Student B", ["calculus", "linear algebra"])

        start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()

        # 1. Category-specific required field validation (Programming Mentorship requires 'language')
        bad_cat = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_PROG, "title": "Python Recursion Help",
            "description": "Need mentorship on recursion and memoization.",
            "initialPricePaise": 10000, "preferredStartAt": start,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": deadline,
            "categoryFields": {},
        }, headers=hdr_a)
        self.assertEqual(bad_cat.status_code, 400)

        # 2. Valid creation, pre-acceptance PATCH edit, and publication
        t = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING, "title": "Remote Linear Algebra Tutoring",
            "description": "Need 1-on-1 concept review of eigenvalues.",
            "requiredSkills": ["calculus"], "initialPricePaise": 10000,
            "preferredStartAt": start, "estimatedDurationMinutes": 60,
            "completionDeadlineAt": deadline,
        }, headers=hdr_a).json()
        edited = self.client.patch(f"/api/v1/tasks/{t['id']}", json={"title": "Remote Linear Algebra & SVD Tutoring"}, headers=hdr_a)
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["title"], "Remote Linear Algebra & SVD Tutoring")
        self.assertEqual(self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_a).status_code, 200)

        # 3. Accept -> post-acceptance PATCH must be rejected (409)
        acc = self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={"expectedPriceVersion": 1, "idempotencyKey": "accept-int-v3"}, headers=hdr_b).json()
        oid = acc["orderId"]
        self.assertEqual(self.client.patch(f"/api/v1/tasks/{t['id']}", json={"title": "Attempt Post-Accept Edit"}, headers=hdr_a).status_code, 409)

        # 4. Single-sided payment + forced reservation expiry -> releases payment & reopens task
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/simulate-payment", json={"idempotencyKey": "pay-exp-1"}, headers=hdr_a).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_a).json()["availableBalancePaise"], 490000)

        # Backdate reservation_expires_at to trigger expiry worker
        conn = server.get_conn(self.tmp.name)
        conn.execute("UPDATE orders SET reservation_expires_at = ? WHERE id = ?", ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), oid))
        conn.close()

        exp_res = self.client.post("/api/v1/admin/workers/run-expiry", headers=self.admin_hdr).json()
        self.assertEqual(exp_res["expiredOrders"], 1)
        self.assertEqual(exp_res["reopenedTasks"], 1)
        # Requester's INR 100 payment was released back!
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_a).json()["availableBalancePaise"], 500000)
        # Task is OPEN again and can be cancelled pre-acceptance
        self.assertEqual(self.client.get(f"/api/v1/tasks/{t['id']}", headers=hdr_a).json()["status"], "OPEN")
        self.assertEqual(self.client.post(f"/api/v1/tasks/{t['id']}/cancel", headers=hdr_a).json()["status"], "CANCELLED")

        # Ledger remains strictly balanced
        metrics = self.client.get("/api/v1/admin/metrics", headers=self.admin_hdr).json()
        self.assertTrue(metrics["ledgerReconciliation"]["balanced"])


if __name__ == "__main__":
    unittest.main()
