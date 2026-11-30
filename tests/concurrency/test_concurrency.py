"""PostgreSQL Concurrency, Locking & Race-Condition Verification Suite."""
from __future__ import annotations

import concurrent.futures
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

TESTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from pg_test_helpers import TEST_INVITE_CODE, setup_fresh_postgres  # noqa: E402

# isort: split
from app.database import db  # noqa: E402
from app.main import app  # noqa: E402
from app.workers.runner import run_once  # noqa: E402

COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"


class TestConcurrencySafety(unittest.TestCase):
    def setUp(self) -> None:
        setup_fresh_postgres()
        self.client = TestClient(app)
        admin_login = self.client.post(
            "/api/v1/auth/login",
            json={"email": "admin@campusconnect.demo", "password": os.environ["DEMO_ADMIN_PASSWORD"]},
        ).json()
        self.admin_hdr = {"Authorization": f"Bearer {admin_login['token']}"}
        self.invite = self.client.post(
            "/api/v1/admin/invitations",
            json={"maxUses": 200, "expiresInHours": 24},
            headers=self.admin_hdr,
        ).json()["code"]

    def _mk_user(self, idx: int, *, skills: list[str] | None = None):
        r = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": f"conc{idx}@nit-demo.edu.in",
                "password": "Password123!",
                "displayName": f"Student {idx}",
                "collegeId": COLLEGE_1,
                "inviteCode": self.invite or TEST_INVITE_CODE,
                "skills": skills or ["python", "calculus"],
                "categoryIds": [CAT_TUTORING],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        hdr = {"Authorization": f"Bearer {data['token']}"}
        v = self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        self.assertEqual(v.status_code, 200, v.text)
        return data["userId"], hdr

    def _create_open_task(self, hdr, *, title: str, start_hours: int = 3, price_paise: int = 10000) -> str:
        start = (datetime.now(timezone.utc) + timedelta(hours=start_hours)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=start_hours + 20)).isoformat()
        t = self.client.post(
            "/api/v1/tasks",
            json={
                "categoryId": CAT_TUTORING,
                "title": title,
                "description": f"{title} — automated PostgreSQL concurrency check.",
                "initialPricePaise": price_paise,
                "preferredStartAt": start,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": deadline,
                "serviceMode": "REMOTE",
                "visibilityScope": "SAME_COLLEGE",
                "categoryFields": {"subject": "Calculus"},
            },
            headers=hdr,
        )
        self.assertEqual(t.status_code, 200, t.text)
        tid = t.json()["id"]
        pub = self.client.post(f"/api/v1/tasks/{tid}/publish", headers=hdr)
        self.assertEqual(pub.status_code, 200, pub.text)
        return tid

    def test_25_simultaneous_acceptances_produce_exactly_one_booking(self) -> None:
        _, hdr_req = self._mk_user(0)
        providers = [self._mk_user(i) for i in range(1, 26)]
        tid = self._create_open_task(hdr_req, title="Concurrency 25-Way Race")

        def attempt_accept(i_hdr):
            i, hdr = i_hdr
            return self.client.post(
                f"/api/v1/tasks/{tid}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": f"race-key-{i}"},
                headers=hdr,
            ).status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
            codes = list(ex.map(attempt_accept, enumerate(p[1] for p in providers)))

        self.assertEqual(codes.count(200), 1, f"Expected exactly 1 success, got: {codes}")
        self.assertEqual(codes.count(409), 24, f"Expected 24 conflicts, got: {codes}")

        with db.get_conn() as conn:
            orders = conn.execute("SELECT COUNT(*) AS c FROM orders WHERE task_id = %s", (tid,)).fetchone()
            conn.commit()
        self.assertEqual(int(orders["c"]), 1)

    def test_duplicate_payment_deposit_and_settlement_idempotency(self) -> None:
        _, hdr_a = self._mk_user(101)
        _, hdr_b = self._mk_user(102)
        tid = self._create_open_task(hdr_a, title="Idempotency Stress Test")
        oid = self.client.post(
            f"/api/v1/tasks/{tid}/accept",
            json={"expectedPriceVersion": 1, "idempotencyKey": "idem-acc"},
            headers=hdr_b,
        ).json()["orderId"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
            p_futs = [
                ex.submit(
                    self.client.post,
                    f"/api/v1/orders/{oid}/simulate-payment",
                    json={"idempotencyKey": f"pay-idem-{i}", "acceptedTerms": True},
                    headers=hdr_a,
                )
                for i in range(5)
            ]
            d_futs = [
                ex.submit(
                    self.client.post,
                    f"/api/v1/orders/{oid}/simulate-deposit",
                    json={"idempotencyKey": f"dep-idem-{i}", "acceptedTerms": True},
                    headers=hdr_b,
                )
                for i in range(5)
            ]
            for f in p_futs + d_futs:
                self.assertEqual(f.result().status_code, 200)

        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/start", headers=hdr_b).status_code, 200)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/complete",
                json={"completionNotes": "Completed all remote tutoring milestones."},
                headers=hdr_b,
            ).status_code,
            200,
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            s_codes = [
                f.result().status_code
                for f in [ex.submit(self.client.post, f"/api/v1/orders/{oid}/confirm", headers=hdr_a) for _ in range(5)]
            ]
        self.assertTrue(all(c == 200 for c in s_codes), f"Unexpected confirm statuses: {s_codes}")

        self.assertEqual(
            self.client.get("/api/v1/simulated-balance", headers=hdr_a).json()["availableBalancePaise"],
            490000,
        )
        self.assertEqual(
            self.client.get("/api/v1/simulated-balance", headers=hdr_b).json()["availableBalancePaise"],
            510000,
        )
        metrics = self.client.get("/api/v1/admin/metrics", headers=self.admin_hdr).json()
        self.assertTrue(metrics["ledgerReconciliation"]["balanced"])

    def test_price_revision_vs_acceptance_and_overlapping_schedule_races(self) -> None:
        _, hdr_req = self._mk_user(201)
        _, hdr_prov = self._mk_user(202)
        tid = self._create_open_task(hdr_req, title="Price vs Accept Race", start_hours=5)

        # Simultaneous price revision (v1 -> v2) and v1 acceptance
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f_price = ex.submit(
                self.client.post,
                f"/api/v1/tasks/{tid}/increase-price",
                json={"newPricePaise": 15000, "expectedPriceVersion": 1},
                headers=hdr_req,
            )
            f_acc = ex.submit(
                self.client.post,
                f"/api/v1/tasks/{tid}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": "p-vs-a-1"},
                headers=hdr_prov,
            )
            r_price = f_price.result()
            r_acc = f_acc.result()

        # Exactly one outcome is coherent: either v1 accepted (so price bump fails 409) OR price bumped to v2 (so stale v1 accept fails 409)
        self.assertNotEqual((r_price.status_code, r_acc.status_code), (200, 200))
        self.assertIn(200, (r_price.status_code, r_acc.status_code))
        self.assertIn(409, (r_price.status_code, r_acc.status_code))

        # Overlapping booking race for same provider (default max_concurrent_commitments=1)
        _, hdr_req2 = self._mk_user(203)
        _, hdr_prov2 = self._mk_user(204)
        self.assertEqual(
            self.client.patch("/api/v1/users/me", json={"maxConcurrentCommitments": 3}, headers=hdr_prov2).status_code,
            200,
        )
        tid_a = self._create_open_task(hdr_req2, title="Overlap A", start_hours=10)
        tid_b = self._create_open_task(hdr_req2, title="Overlap B", start_hours=10)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(
                self.client.post,
                f"/api/v1/tasks/{tid_a}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": "overlap-key-a"},
                headers=hdr_prov2,
            )
            fb = ex.submit(
                self.client.post,
                f"/api/v1/tasks/{tid_b}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": "overlap-key-b"},
                headers=hdr_prov2,
            )
            codes = sorted([fa.result().status_code, fb.result().status_code])
        self.assertEqual(codes, [200, 409])

    def test_expiry_cancellation_dispute_and_multi_worker_races(self) -> None:
        _, hdr_req = self._mk_user(301)
        _, hdr_prov = self._mk_user(302)

        # 1. Expiration vs Commitment race + multi-worker SKIP LOCKED safety
        tid1 = self._create_open_task(hdr_req, title="Expiry vs Commit Race", start_hours=14)
        oid1 = self.client.post(
            f"/api/v1/tasks/{tid1}/accept",
            json={"expectedPriceVersion": 1, "idempotencyKey": "exp-race-acc"},
            headers=hdr_prov,
        ).json()["orderId"]
        # Force reservation deadline into the past
        with db.transaction() as conn:
            conn.execute("UPDATE orders SET reservation_expires_at = NOW() - INTERVAL '1 minute' WHERE id = %s", (oid1,))

        # Run 4 concurrent workers + late commitment simultaneously
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            worker_futs = [ex.submit(run_once) for _ in range(4)]
            late_pay = ex.submit(
                self.client.post,
                f"/api/v1/orders/{oid1}/simulate-payment",
                json={"idempotencyKey": "late-pay-1", "acceptedTerms": True},
                headers=hdr_req,
            )
            worker_results = [f.result() for f in worker_futs]
            pay_res = late_pay.result()

        self.assertEqual(pay_res.status_code, 409)
        total_expired = sum(w["expiredOrders"] for w in worker_results)
        self.assertEqual(total_expired, 1, f"Expected exactly 1 worker to expire order, got: {worker_results}")

        # 2. Completion confirmation vs Dispute race
        tid2 = self._create_open_task(hdr_req, title="Confirm vs Dispute Race", start_hours=18)
        oid2 = self.client.post(
            f"/api/v1/tasks/{tid2}/accept",
            json={"expectedPriceVersion": 1, "idempotencyKey": "cd-acc"},
            headers=hdr_prov,
        ).json()["orderId"]
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid2}/simulate-payment",
                json={"idempotencyKey": "cd-pay", "acceptedTerms": True},
                headers=hdr_req,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid2}/simulate-deposit",
                json={"idempotencyKey": "cd-dep", "acceptedTerms": True},
                headers=hdr_prov,
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid2}/start", headers=hdr_prov).status_code, 200)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid2}/complete",
                json={"completionNotes": "Delivered full notes."},
                headers=hdr_prov,
            ).status_code,
            200,
        )

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            f_conf = ex.submit(self.client.post, f"/api/v1/orders/{oid2}/confirm", headers=hdr_req)
            f_disp = ex.submit(
                self.client.post,
                f"/api/v1/orders/{oid2}/disputes",
                json={"reason": "Testing simultaneous confirm vs dispute race."},
                headers=hdr_req,
            )
            race_codes = sorted([f_conf.result().status_code, f_disp.result().status_code])
        self.assertEqual(race_codes, [200, 409])

        metrics = self.client.get("/api/v1/admin/metrics", headers=self.admin_hdr).json()
        self.assertTrue(metrics["ledgerReconciliation"]["balanced"])


if __name__ == "__main__":
    unittest.main()
