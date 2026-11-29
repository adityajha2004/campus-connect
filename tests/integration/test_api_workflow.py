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


class TestIntegrationWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        server.DB_PATH = self.tmp.name
        server.init_db(self.tmp.name)
        self.client = TestClient(server.app)

    def tearDown(self):
        for ext in ("", "-wal", "-shm"):
            p = self.tmp.name + ext
            if os.path.exists(p):
                os.remove(p)

    def _register_and_verify(self, email, name, skills=None):
        r = self.client.post("/api/v1/auth/register", json={
            "email": email, "password": "Password123!", "displayName": name,
            "collegeId": COLLEGE_1, "skills": skills or ["python", "calculus"],
            "categoryIds": [CAT_TUTORING],
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        hdr = {"Authorization": f"Bearer {data['token']}"}
        v = self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        self.assertEqual(v.status_code, 200)
        self.assertEqual(v.json()["status"], "VERIFIED")
        return data["userId"], hdr

    def test_full_28_step_marketplace_lifecycle(self):
        uid_a, hdr_a = self._register_and_verify("studenta@nit-demo.edu.in", "Student A")
        uid_b, hdr_b = self._register_and_verify("studentb@nit-demo.edu.in", "Student B", ["calculus", "linear algebra"])

        start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()

        # Create & publish task at INR 100 (10,000 paise)
        t = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING,
            "title": "Remote Linear Algebra Tutoring",
            "description": "Need 1-on-1 concept review of eigenvalues and eigenvectors.",
            "requiredSkills": ["calculus", "linear algebra"],
            "initialPricePaise": 10000,
            "preferredStartAt": start,
            "estimatedDurationMinutes": 60,
            "completionDeadlineAt": deadline,
            "serviceMode": "REMOTE",
            "visibilityScope": "SAME_COLLEGE",
        }, headers=hdr_a).json()

        pub = self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_a)
        self.assertEqual(pub.status_code, 200)

        # Student A sees Student B in recommended providers
        recs = self.client.get(f"/api/v1/matching/tasks/{t['id']}/providers", headers=hdr_a).json()["items"]
        self.assertTrue(any(p["providerId"] == uid_b for p in recs))

        # Student B discovers task in matching feed
        feed = self.client.get("/api/v1/matching/feed", headers=hdr_b).json()["items"]
        self.assertTrue(any(item["id"] == t["id"] for item in feed))

        # Student B accepts at price_version 1
        acc = self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={
            "expectedPriceVersion": 1, "idempotencyKey": "accept-int-1",
        }, headers=hdr_b).json()
        oid = acc["orderId"]
        self.assertEqual(acc["depositAmountPaise"], 1000)

        # Dual simulated commitments
        p_res = self.client.post(f"/api/v1/orders/{oid}/simulate-payment", json={"idempotencyKey": "pay-int-1"}, headers=hdr_a)
        self.assertEqual(p_res.status_code, 200)
        self.assertFalse(p_res.json()["orderActivated"])

        d_res = self.client.post(f"/api/v1/orders/{oid}/simulate-deposit", json={"idempotencyKey": "dep-int-1"}, headers=hdr_b)
        self.assertEqual(d_res.status_code, 200)
        self.assertTrue(d_res.json()["orderActivated"])

        # Authorized conversation created & messaging works
        order = self.client.get(f"/api/v1/orders/{oid}", headers=hdr_a).json()
        cid = order["conversationId"]
        self.assertIsNotNone(cid)
        m1 = self.client.post(f"/api/v1/conversations/{cid}/messages", json={"clientMessageId": "msg-int-1", "body": "Ready for our tutoring session!"}, headers=hdr_a)
        self.assertEqual(m1.status_code, 200)

        # Start, complete, confirm & settle
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/start", headers=hdr_b).status_code, 200)
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/complete", json={"completionNotes": "Covered all eigenvalue problems."}, headers=hdr_b).status_code, 200)
        conf = self.client.post(f"/api/v1/orders/{oid}/confirm", headers=hdr_a).json()
        self.assertEqual(conf["status"], "SETTLED")
        self.assertEqual(conf["settlement"]["provider_service_earnings_paise"], 10000)
        self.assertEqual(conf["settlement"]["provider_deposit_returned_paise"], 1000)

        # Verify balances: A = 500000 - 10000 = 490000; B = 500000 - 1000 + 11000 = 510000
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_a).json()["availableBalancePaise"], 490000)
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_b).json()["availableBalancePaise"], 510000)

        # Review updates category-specific reputation
        rev = self.client.post("/api/v1/reviews", json={"orderId": oid, "rating": 5, "comment": "Super clear explanation!"}, headers=hdr_a)
        self.assertEqual(rev.status_code, 200)
        rep = self.client.get(f"/api/v1/users/{uid_b}/reputation", headers=hdr_a).json()
        self.assertEqual(rep["categories"][0]["avg_rating"], 5.0)
        self.assertEqual(rep["categories"][0]["completed_order_count"], 1)

        # Verify admin ledger reconciliation
        admin_tok = self.client.post("/api/v1/auth/login", json={"email": "admin@campusconnect.demo", "password": "AdminDemo123!"}).json()["token"]
        metrics = self.client.get("/api/v1/admin/metrics", headers={"Authorization": f"Bearer {admin_tok}"}).json()
        self.assertTrue(metrics["ledgerReconciliation"]["balanced"])


if __name__ == "__main__":
    unittest.main()
