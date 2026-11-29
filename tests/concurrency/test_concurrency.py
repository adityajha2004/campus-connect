import concurrent.futures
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


class TestConcurrencySafety(unittest.TestCase):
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

    def _mk_user(self, idx):
        r = self.client.post("/api/v1/auth/register", json={
            "email": f"conc{idx}@nit-demo.edu.in", "password": "Password123!",
            "displayName": f"Student {idx}", "collegeId": COLLEGE_1,
        }).json()
        hdr = {"Authorization": f"Bearer {r['token']}"}
        self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        return r["userId"], hdr

    def test_25_simultaneous_acceptances_produce_exactly_one_booking(self):
        _, hdr_req = self._mk_user(0)
        providers = [self._mk_user(i) for i in range(1, 26)]

        start = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        t = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING, "title": "Concurrency Test Task",
            "description": "Testing 25 simultaneous provider acceptances.",
            "initialPricePaise": 10000, "preferredStartAt": start,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": deadline,
        }, headers=hdr_req).json()
        self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_req)

        def attempt_accept(i_hdr):
            i, hdr = i_hdr
            return self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={
                "expectedPriceVersion": 1, "idempotencyKey": f"race-key-{i}",
            }, headers=hdr).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
            codes = list(ex.map(attempt_accept, enumerate(p[1] for p in providers)))

        self.assertEqual(codes.count(200), 1, f"Expected exactly 1 success, got: {codes}")
        self.assertEqual(codes.count(409), 24, f"Expected 24 conflicts, got: {codes}")

    def test_duplicate_payment_deposit_and_settlement_idempotency(self):
        _, hdr_a = self._mk_user(101)
        _, hdr_b = self._mk_user(102)
        start = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        t = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING, "title": "Idempotency Stress Test",
            "description": "Testing concurrent payment, deposit, and settlement replays.",
            "initialPricePaise": 10000, "preferredStartAt": start,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": deadline,
        }, headers=hdr_a).json()
        self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_a)
        oid = self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={"expectedPriceVersion": 1, "idempotencyKey": "idem-acc"}, headers=hdr_b).json()["orderId"]

        # 10 concurrent payment & deposit calls
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
            p_futs = [ex.submit(self.client.post, f"/api/v1/orders/{oid}/simulate-payment", json={"idempotencyKey": f"pay-idem-{i}"}, headers=hdr_a) for i in range(5)]
            d_futs = [ex.submit(self.client.post, f"/api/v1/orders/{oid}/simulate-deposit", json={"idempotencyKey": f"dep-idem-{i}"}, headers=hdr_b) for i in range(5)]
            for f in p_futs + d_futs:
                self.assertEqual(f.result().status_code, 200)

        # Start, complete, and 5 concurrent confirm/settlement calls
        self.client.post(f"/api/v1/orders/{oid}/start", headers=hdr_b)
        self.client.post(f"/api/v1/orders/{oid}/complete", json={"completionNotes": "Done"}, headers=hdr_b)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            s_codes = [f.result().status_code for f in [ex.submit(self.client.post, f"/api/v1/orders/{oid}/confirm", headers=hdr_a) for _ in range(5)]]
        self.assertTrue(all(c == 200 for c in s_codes))

        # Balances must reflect exactly ONE debit and ONE payout
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_a).json()["availableBalancePaise"], 490000)
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_b).json()["availableBalancePaise"], 510000)

        admin_tok = self.client.post("/api/v1/auth/login", json={"email": "admin@campusconnect.demo", "password": "AdminDemo123!"}).json()["token"]
        metrics = self.client.get("/api/v1/admin/metrics", headers={"Authorization": f"Bearer {admin_tok}"}).json()
        self.assertTrue(metrics["ledgerReconciliation"]["balanced"])


if __name__ == "__main__":
    unittest.main()
