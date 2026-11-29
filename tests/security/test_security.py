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


class TestSecurityControls(unittest.TestCase):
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

    def _mk_user(self, email, name, verify=True):
        r = self.client.post("/api/v1/auth/register", json={
            "email": email, "password": "Password123!", "displayName": name, "collegeId": COLLEGE_1,
        }).json()
        hdr = {"Authorization": f"Bearer {r['token']}"}
        if verify:
            self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        return r["userId"], hdr

    def test_security_boundaries(self):
        # 1. Unauthenticated access rejected
        self.assertEqual(self.client.get("/api/v1/users/me").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/admin/metrics").status_code, 401)

        _, hdr_a = self._mk_user("sec_a@nit-demo.edu.in", "Sec A")
        _, hdr_b = self._mk_user("sec_b@nit-demo.edu.in", "Sec B")
        _, hdr_c = self._mk_user("sec_c@nit-demo.edu.in", "Sec C (Intruder)")

        # 2. Privilege escalation rejected
        self.assertEqual(self.client.get("/api/v1/admin/metrics", headers=hdr_a).status_code, 403)
        self.assertEqual(self.client.patch("/api/v1/users/me", json={"role": "ADMIN"}, headers=hdr_a).status_code, 403)
        self.assertEqual(self.client.patch("/api/v1/users/me", json={"verificationStatus": "VERIFIED"}, headers=hdr_a).status_code, 403)

        # 3. Prohibited academic dishonesty request blocked
        start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        bad = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING, "title": "Take my exam tomorrow",
            "description": "Need exam impersonation for final test.",
            "initialPricePaise": 10000, "preferredStartAt": start,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": deadline,
        }, headers=hdr_a)
        self.assertEqual(bad.status_code, 400)

        # 4. Stale price version acceptance rejected
        t = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING, "title": "Valid Python Mentorship",
            "description": "Guided debugging and recursion practice.",
            "initialPricePaise": 10000, "preferredStartAt": start,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": deadline,
        }, headers=hdr_a).json()
        self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_a)
        self.client.post(f"/api/v1/tasks/{t['id']}/increase-price", json={"newPricePaise": 15000, "expectedPriceVersion": 1}, headers=hdr_a)
        stale = self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={"expectedPriceVersion": 1, "idempotencyKey": "stale-1"}, headers=hdr_b)
        self.assertEqual(stale.status_code, 409)

        # 5. Cross-account order & conversation leakage rejected
        acc = self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={"expectedPriceVersion": 2, "idempotencyKey": "fresh-1"}, headers=hdr_b).json()
        oid = acc["orderId"]
        self.client.post(f"/api/v1/orders/{oid}/simulate-payment", json={"idempotencyKey": "sp-1"}, headers=hdr_a)
        self.client.post(f"/api/v1/orders/{oid}/simulate-deposit", json={"idempotencyKey": "sd-1"}, headers=hdr_b)
        cid = self.client.get(f"/api/v1/orders/{oid}", headers=hdr_a).json()["conversationId"]

        self.assertEqual(self.client.get(f"/api/v1/orders/{oid}", headers=hdr_c).status_code, 403)
        self.assertEqual(self.client.get(f"/api/v1/orders/{oid}/financial-summary", headers=hdr_c).status_code, 403)
        self.assertEqual(self.client.get(f"/api/v1/conversations/{cid}/messages", headers=hdr_c).status_code, 403)
        self.assertEqual(self.client.post(f"/api/v1/conversations/{cid}/messages", json={"clientMessageId": "msg-intrude-1", "body": "intrude"}, headers=hdr_c).status_code, 403)

        # 6. Unauthorized financial confirmation rejected (provider trying to pay requester's part)
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/confirm", headers=hdr_b).status_code, 403)


if __name__ == "__main__":
    unittest.main()
