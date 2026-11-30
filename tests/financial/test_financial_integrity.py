"""Database-Backed PostgreSQL Financial Invariants, Ledger & Settlement Test Suite."""
from __future__ import annotations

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
from app.services.ledger import get_order_financial_reconciliation, post_double_entry, reconcile_system_ledger  # noqa: E402
from app.workers.runner import run_once  # noqa: E402

COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"


class TestFinancialIntegrityV5(unittest.TestCase):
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
            json={"maxUses": 50, "expiresInHours": 24},
            headers=self.admin_hdr,
        ).json()["code"]

    def _mk_user(self, email: str, name: str):
        r = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "Password123!",
                "displayName": name,
                "collegeId": COLLEGE_1,
                "inviteCode": self.invite or TEST_INVITE_CODE,
                "skills": ["python", "calculus"],
                "categoryIds": [CAT_TUTORING],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        hdr = {"Authorization": f"Bearer {data['token']}"}
        self.assertEqual(
            self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr).status_code,
            200,
        )
        return data["userId"], hdr

    def _mk_accepted_order(self, hdr_req, hdr_prov, *, price_paise: int = 10000, start_hours: int = 3) -> str:
        start = (datetime.now(timezone.utc) + timedelta(hours=start_hours)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=start_hours + 20)).isoformat()
        t = self.client.post(
            "/api/v1/tasks",
            json={
                "categoryId": CAT_TUTORING,
                "title": f"Financial Test Task {start_hours}",
                "description": "Financial integrity verification task.",
                "initialPricePaise": price_paise,
                "preferredStartAt": start,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": deadline,
                "serviceMode": "REMOTE",
                "visibilityScope": "SAME_COLLEGE",
                "categoryFields": {"subject": "Calculus"},
            },
            headers=hdr_req,
        )
        self.assertEqual(t.status_code, 200, t.text)
        tid = t.json()["id"]
        self.assertEqual(self.client.post(f"/api/v1/tasks/{tid}/publish", headers=hdr_req).status_code, 200)
        acc = self.client.post(
            f"/api/v1/tasks/{tid}/accept",
            json={"expectedPriceVersion": 1, "idempotencyKey": f"fin-acc-{tid}"},
            headers=hdr_prov,
        )
        self.assertEqual(acc.status_code, 200, acc.text)
        return acc.json()["orderId"]

    def test_partial_commitments_optional_fees_and_zero_obligations(self) -> None:
        _, hdr_a = self._mk_user("fin_a@nit-demo.edu.in", "Fin A")
        _, hdr_b = self._mk_user("fin_b@nit-demo.edu.in", "Fin B")

        # 1. Neither party committed -> cancel releases 0 cleanly
        oid_none = self._mk_accepted_order(hdr_a, hdr_b, start_hours=3)
        r_none = self.client.post(f"/api/v1/orders/{oid_none}/cancel", json={"noFault": True}, headers=hdr_a)
        self.assertEqual(r_none.status_code, 200)
        sum_none = self.client.get(f"/api/v1/orders/{oid_none}/financial-summary", headers=hdr_a).json()
        self.assertEqual(sum_none["actualCommittedPaise"], 0)
        self.assertEqual(sum_none["remainingHeldPaise"], 0)
        self.assertTrue(sum_none["conservationVerified"])

        # 2. Requester-only committed -> cancel refunds requester, releases 0 from provider
        oid_req_only = self._mk_accepted_order(hdr_a, hdr_b, start_hours=6)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid_req_only}/simulate-payment",
                json={"idempotencyKey": "fin-req-only-pay", "acceptedTerms": True},
                headers=hdr_a,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/api/v1/orders/{oid_req_only}/cancel", json={"noFault": True}, headers=hdr_a).status_code,
            200,
        )
        sum_req = self.client.get(f"/api/v1/orders/{oid_req_only}/financial-summary", headers=hdr_a).json()
        self.assertEqual(sum_req["actualCommittedPaise"], 10000)
        self.assertEqual(sum_req["remainingHeldPaise"], 0)
        self.assertTrue(sum_req["conservationVerified"])

        # 3. Provider-only committed -> cancel refunds provider deposit
        oid_prov_only = self._mk_accepted_order(hdr_a, hdr_b, start_hours=9)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid_prov_only}/simulate-deposit",
                json={"idempotencyKey": "fin-prov-only-dep", "acceptedTerms": True},
                headers=hdr_b,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/api/v1/orders/{oid_prov_only}/cancel", json={"noFault": True}, headers=hdr_b).status_code,
            200,
        )
        sum_prov = self.client.get(f"/api/v1/orders/{oid_prov_only}/financial-summary", headers=hdr_b).json()
        self.assertEqual(sum_prov["actualCommittedPaise"], 1000)
        self.assertEqual(sum_prov["remainingHeldPaise"], 0)
        self.assertTrue(sum_prov["conservationVerified"])

        # 4. Optional requester fee (5% = 500 paise) + expiration release
        with db.transaction() as conn:
            conn.execute(
                "UPDATE financial_policy_versions SET success_commission_bps = 500 WHERE version = 'v1'"
            )
        oid_fee = self._mk_accepted_order(hdr_a, hdr_b, start_hours=12)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid_fee}/simulate-payment",
                json={"idempotencyKey": "fin-fee-pay", "acceptedTerms": True},
                headers=hdr_a,
            ).status_code,
            200,
        )
        with db.transaction() as conn:
            conn.execute("UPDATE orders SET reservation_expires_at = NOW() - INTERVAL '1 minute' WHERE id = %s", (oid_fee,))
        run_once()
        sum_fee = self.client.get(f"/api/v1/orders/{oid_fee}/financial-summary", headers=hdr_a).json()
        self.assertEqual(sum_fee["actualCommittedPaise"], 10500)
        self.assertEqual(sum_fee["remainingHeldPaise"], 0)
        self.assertTrue(sum_fee["conservationVerified"])

        # 5. Zero-value obligations (0% deposit, 0% fee) -> NOT_REQUIRED deposit, order activates on payment alone
        with db.transaction() as conn:
            conn.execute(
                "UPDATE financial_policy_versions SET provider_deposit_bps = 0, success_commission_bps = 0 WHERE version = 'v1'"
            )
        oid_zero = self._mk_accepted_order(hdr_a, hdr_b, start_hours=15)
        order_zero = self.client.get(f"/api/v1/orders/{oid_zero}", headers=hdr_a).json()
        self.assertEqual(order_zero["depositStatus"], "NOT_REQUIRED")
        pay_zero = self.client.post(
            f"/api/v1/orders/{oid_zero}/simulate-payment",
            json={"idempotencyKey": "fin-zero-pay", "acceptedTerms": True},
            headers=hdr_a,
        )
        self.assertEqual(pay_zero.status_code, 200)
        self.assertTrue(pay_zero.json()["orderActivated"])

        # Both balances remain exact (500000 for B, 490000 for A while oid_zero is in escrow)
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_a).json()["availableBalancePaise"], 490000)
        self.assertEqual(self.client.get("/api/v1/simulated-balance", headers=hdr_b).json()["availableBalancePaise"], 500000)

        rec = self.client.get("/api/v1/admin/reconciliation", headers=self.admin_hdr).json()
        self.assertTrue(rec["balanced"])

    def test_completion_cancellation_guard_insufficient_funds_and_db_triggers(self) -> None:
        uid_a, hdr_a = self._mk_user("guard_a@nit-demo.edu.in", "Guard A")
        _, hdr_b = self._mk_user("guard_b@nit-demo.edu.in", "Guard B")
        oid = self._mk_accepted_order(hdr_a, hdr_b, start_hours=3)

        # Missing consent rejected
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-payment",
                json={"idempotencyKey": "no-consent", "acceptedTerms": False},
                headers=hdr_a,
            ).status_code,
            400,
        )

        # Insufficient balance rejected cleanly without partial ledger writes
        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE simulated_account_balances ab
                SET balance_paise = 500
                FROM simulated_accounts sa
                WHERE sa.id = ab.account_id AND sa.account_code = %s
                """,
                (f"USER:{uid_a}:AVAILABLE",),
            )
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-payment",
                json={"idempotencyKey": "low-bal", "acceptedTerms": True},
                headers=hdr_a,
            ).status_code,
            400,
        )
        # Restore balance & complete until COMPLETION_SUBMITTED
        with db.transaction() as conn:
            conn.execute(
                """
                UPDATE simulated_account_balances ab
                SET balance_paise = 500000
                FROM simulated_accounts sa
                WHERE sa.id = ab.account_id AND sa.account_code = %s
                """,
                (f"USER:{uid_a}:AVAILABLE",),
            )
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-payment",
                json={"idempotencyKey": "guard-pay-1", "acceptedTerms": True},
                headers=hdr_a,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-deposit",
                json={"idempotencyKey": "guard-dep-1", "acceptedTerms": True},
                headers=hdr_b,
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/start", headers=hdr_b).status_code, 200)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/complete",
                json={"completionNotes": "Submitted complete work."},
                headers=hdr_b,
            ).status_code,
            200,
        )
        # Cancellation after COMPLETION_SUBMITTED MUST be rejected (409)
        self.assertEqual(
            self.client.post(f"/api/v1/orders/{oid}/cancel", json={"noFault": True}, headers=hdr_a).status_code,
            409,
        )
        self.assertEqual(self.client.post(f"/api/v1/orders/{oid}/confirm", headers=hdr_a).status_code, 200)

        # DB-level triggers prevent negative non-faucet balances & ledger mutation
        with self.assertRaises(Exception):
            with db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE simulated_account_balances ab
                    SET balance_paise = -1
                    FROM simulated_accounts sa
                    WHERE sa.id = ab.account_id AND sa.account_code = %s
                    """,
                    (f"USER:{uid_a}:AVAILABLE",),
                )
        with self.assertRaises(Exception):
            with db.transaction() as conn:
                conn.execute("UPDATE ledger_entries SET amount_paise = 1 WHERE amount_paise > 0")
        with self.assertRaises(Exception):
            with db.transaction() as conn:
                conn.execute("DELETE FROM settlements")

        # Unbalanced or zero-amount post_double_entry rejected
        with db.transaction() as conn:
            acct_a = conn.execute(
                "SELECT id FROM simulated_accounts WHERE account_code = %s",
                (f"USER:{uid_a}:AVAILABLE",),
            ).fetchone()["id"]
            with self.assertRaises(Exception):
                post_double_entry(
                    conn,
                    tx_type="INVALID",
                    description="Bad zero entry",
                    entries=[{"account_id": str(acct_a), "entry_type": "DEBIT", "amount_paise": 0}],
                )
            self.assertTrue(get_order_financial_reconciliation(conn, oid)["conservationVerified"])
            self.assertTrue(reconcile_system_ledger(conn)["balanced"])


if __name__ == "__main__":
    unittest.main()
