"""PostgreSQL Application Security, Auth Lifecycle, RLS & Isolation Test Suite."""
from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

TESTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from pg_test_helpers import setup_fresh_postgres  # noqa: E402

# isort: split
from app.core.security import create_jwt  # noqa: E402
from app.database import db  # noqa: E402
from app.main import app  # noqa: E402
from app.routers.auth import set_reset_delivery_hook  # noqa: E402

COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
COLLEGE_2 = "11111111-1111-4111-8111-111111111102"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"


class TestSecurityControlsV5(unittest.TestCase):
    def setUp(self) -> None:
        setup_fresh_postgres()
        self.client = TestClient(app)
        admin_login = self.client.post(
            "/api/v1/auth/login",
            json={"email": "admin@campusconnect.demo", "password": os.environ["DEMO_ADMIN_PASSWORD"]},
        ).json()
        self.admin_hdr = {"Authorization": f"Bearer {admin_login['token']}"}
        self.bulk_invite = self.client.post(
            "/api/v1/admin/invitations",
            json={"maxUses": 30, "expiresInHours": 24},
            headers=self.admin_hdr,
        ).json()["code"]

    def tearDown(self) -> None:
        set_reset_delivery_hook(None)

    def _mk_user(
        self,
        email: str,
        name: str,
        college_id: str = COLLEGE_1,
        verify: bool = True,
        invite_code: str | None = None,
    ):
        r = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "password": "Password123!",
                "displayName": name,
                "collegeId": college_id,
                "inviteCode": invite_code or self.bulk_invite,
                "skills": ["python", "calculus"],
                "categoryIds": [CAT_TUTORING],
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        hdr = {"Authorization": f"Bearer {data['token']}"}
        if verify:
            self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        return data["userId"], hdr, data["refreshToken"]

    def test_p0_auth_invitations_refresh_rotation_and_secure_reset(self) -> None:
        # 1. Missing or invalid invitation rejected (403)
        r_miss = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": "noinv@nit-demo.edu.in",
                "password": "Password123!",
                "displayName": "No Inv",
                "collegeId": COLLEGE_1,
            },
        )
        self.assertEqual(r_miss.status_code, 403)

        r_bad = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": "badinv@nit-demo.edu.in",
                "password": "Password123!",
                "displayName": "Bad Inv",
                "collegeId": COLLEGE_1,
                "inviteCode": "FAKE-CODE-999",
            },
        )
        self.assertEqual(r_bad.status_code, 403)

        # 2. Single-use invitation succeeds once, then exhausted fails (403)
        one_code = self.client.post(
            "/api/v1/admin/invitations",
            json={"maxUses": 1, "expiresInHours": 24},
            headers=self.admin_hdr,
        ).json()["code"]
        uid_1, hdr_1, ref_1 = self._mk_user("single1@nit-demo.edu.in", "Single One", invite_code=one_code)
        r_reuse = self.client.post(
            "/api/v1/auth/register",
            json={
                "email": "single2@nit-demo.edu.in",
                "password": "Password123!",
                "displayName": "Single Two",
                "collegeId": COLLEGE_1,
                "inviteCode": one_code,
            },
        )
        self.assertEqual(r_reuse.status_code, 403)

        # 3. Password verification
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login",
                json={"email": "single1@nit-demo.edu.in", "password": "Password123!"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login",
                json={"email": "single1@nit-demo.edu.in", "password": "WrongPassword!"},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login",
                json={"email": "nobody@nit-demo.edu.in", "password": "Password123!"},
            ).status_code,
            401,
        )

        # 4. Refresh-token rotation & reuse detection
        ref_res = self.client.post("/api/v1/auth/refresh", json={"refreshToken": ref_1})
        self.assertEqual(ref_res.status_code, 200)
        new_ref = ref_res.json()["refreshToken"]
        self.assertNotEqual(new_ref, ref_1)
        # Reusing old refresh token must fail AND revoke the rotated family
        self.assertEqual(self.client.post("/api/v1/auth/refresh", json={"refreshToken": ref_1}).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/refresh", json={"refreshToken": new_ref}).status_code, 401)

        # 5. Expired / malformed / wrong-type JWTs rejected (401)
        expired_tok = create_jwt({"sub": uid_1, "role": "STUDENT"}, token_type="access", expires_sec=-10)
        self.assertEqual(
            self.client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {expired_tok}"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.get("/api/v1/users/me", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code,
            401,
        )
        sse_tok = create_jwt({"sub": uid_1, "role": "STUDENT"}, token_type="sse_ticket", expires_sec=60)
        self.assertEqual(
            self.client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {sse_tok}"}).status_code,
            401,
        )

        # 6. Logout revokes active access token immediately (401 on reuse)
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers=hdr_1).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/users/me", headers=hdr_1).status_code, 401)

        # 7. Password reset never exposes raw token in HTTP response & invalidates old sessions
        captured: dict[str, str] = {}
        set_reset_delivery_hook(lambda email, tok: captured.update({"email": email, "tok": tok}))
        login_before = self.client.post(
            "/api/v1/auth/login",
            json={"email": "single1@nit-demo.edu.in", "password": "Password123!"},
        ).json()
        old_hdr = {"Authorization": f"Bearer {login_before['token']}"}

        req_reset = self.client.post("/api/v1/auth/password-reset/request", json={"email": "single1@nit-demo.edu.in"})
        self.assertEqual(req_reset.status_code, 200)
        self.assertNotIn("resetToken", req_reset.text)
        self.assertNotIn(captured["tok"], req_reset.text)

        conf_reset = self.client.post(
            "/api/v1/auth/password-reset/confirm",
            json={"resetToken": captured["tok"], "newPassword": "NewPassword456!"},
        )
        self.assertEqual(conf_reset.status_code, 200)
        # Token reuse rejected & old session invalidated by token_version bump
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/password-reset/confirm",
                json={"resetToken": captured["tok"], "newPassword": "AnotherPassword789!"},
            ).status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/v1/users/me", headers=old_hdr).status_code, 401)

        # 8. Disabled account rejected even with a valid unexpired token (403)
        uid_dis, hdr_dis, _ = self._mk_user("disableme@nit-demo.edu.in", "Disable Me")
        self.assertEqual(self.client.get("/api/v1/users/me", headers=hdr_dis).status_code, 200)
        self.assertEqual(
            self.client.post(
                f"/api/v1/admin/users/{uid_dis}/status",
                json={"isActive": False, "reason": "Security test disable"},
                headers=self.admin_hdr,
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get("/api/v1/users/me", headers=hdr_dis).status_code, 403)

    def test_visibility_privilege_idempotency_and_postgres_rls(self) -> None:
        self.assertEqual(self.client.get("/api/v1/users/me").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/admin/metrics").status_code, 401)

        uid_a, hdr_a, _ = self._mk_user("sec_a@nit-demo.edu.in", "Sec A", COLLEGE_1)
        uid_b, hdr_b, _ = self._mk_user("sec_b@nit-demo.edu.in", "Sec B", COLLEGE_1)
        uid_c, hdr_c, _ = self._mk_user("sec_c@nit-demo.edu.in", "Sec C", COLLEGE_1)
        _, hdr_other_col, _ = self._mk_user("other@rsdc-demo.edu.in", "Other College", COLLEGE_2)

        # Unauthorized role & verification self-escalation rejected (403)
        self.assertEqual(self.client.get("/api/v1/admin/metrics", headers=hdr_a).status_code, 403)
        self.assertEqual(self.client.patch("/api/v1/users/me", json={"role": "ADMIN"}, headers=hdr_a).status_code, 403)
        self.assertEqual(
            self.client.patch("/api/v1/users/me", json={"verificationStatus": "VERIFIED"}, headers=hdr_a).status_code,
            403,
        )

        # Public profile must NOT expose private email or password_hash
        pub_prof = self.client.get(f"/api/v1/users/{uid_a}/public-profile", headers=hdr_b).json()
        self.assertNotIn("email", pub_prof)
        self.assertNotIn("password_hash", pub_prof)

        # SAME_COLLEGE task cannot be accessed or accepted by student from another college
        start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        t = self.client.post(
            "/api/v1/tasks",
            json={
                "categoryId": CAT_TUTORING,
                "title": "College-Scoped Tutoring",
                "description": "Same-college visibility test task.",
                "initialPricePaise": 10000,
                "preferredStartAt": start,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": deadline,
                "visibilityScope": "SAME_COLLEGE",
                "categoryFields": {"subject": "Calculus"},
            },
            headers=hdr_a,
        ).json()
        self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_a)

        self.assertEqual(self.client.get(f"/api/v1/tasks/{t['id']}", headers=hdr_other_col).status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/api/v1/tasks/{t['id']}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": "xcol-acc-1"},
                headers=hdr_other_col,
            ).status_code,
            403,
        )

        # Actor-scoped idempotency & cross-account order/chat isolation
        acc = self.client.post(
            f"/api/v1/tasks/{t['id']}/accept",
            json={"expectedPriceVersion": 1, "idempotencyKey": "shared-idem-key"},
            headers=hdr_b,
        )
        self.assertEqual(acc.status_code, 200)
        oid = acc.json()["orderId"]

        # Conflicting payload under same actor+key rejected (409)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-payment",
                json={"idempotencyKey": "pay-conflict-1", "acceptedTerms": True},
                headers=hdr_a,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-payment",
                json={"idempotencyKey": "pay-conflict-1", "acceptedTerms": False},
                headers=hdr_a,
            ).status_code,
            409,
        )

        # User C cannot read Order, Financial Summary, or Deposit on A/B's order
        self.assertEqual(self.client.get(f"/api/v1/orders/{oid}", headers=hdr_c).status_code, 403)
        self.assertEqual(self.client.get(f"/api/v1/orders/{oid}/financial-summary", headers=hdr_c).status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-deposit",
                json={"idempotencyKey": "c-steal-dep", "acceptedTerms": True},
                headers=hdr_c,
            ).status_code,
            403,
        )

        # Activate order & verify conversation membership isolation
        self.assertEqual(
            self.client.post(
                f"/api/v1/orders/{oid}/simulate-deposit",
                json={"idempotencyKey": "b-dep-1", "acceptedTerms": True},
                headers=hdr_b,
            ).status_code,
            200,
        )
        cid = self.client.get(f"/api/v1/orders/{oid}", headers=hdr_a).json()["conversationId"]
        self.assertEqual(self.client.get(f"/api/v1/conversations/{cid}/messages", headers=hdr_c).status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/api/v1/conversations/{cid}/messages",
                json={"clientMessageId": "intrude-1", "body": "Unauthorized message"},
                headers=hdr_c,
            ).status_code,
            403,
        )

        # Database-level PostgreSQL Row Level Security (RLS) enforcement under campusconnect_authenticated
        with db.transaction() as conn:
            conn.execute("SET LOCAL ROLE campusconnect_authenticated")
            conn.execute("SELECT set_config('app.current_user_id', %s, true)", (uid_c,))
            # User C cannot read User A/B's order or ledger accounts via SQL (RLS filters out)
            c_orders = conn.execute("SELECT * FROM orders WHERE id = %s", (oid,)).fetchall()
            self.assertEqual(len(c_orders), 0)
            c_accts = conn.execute(
                "SELECT * FROM simulated_accounts WHERE owner_user_id = %s",
                (uid_a,),
            ).fetchall()
            self.assertEqual(len(c_accts), 0)

        # Non-admin student cannot read admin demo_invitations table (table privileges / RLS)
        with self.assertRaises(Exception):
            with db.transaction() as conn:
                conn.execute("SET LOCAL ROLE campusconnect_authenticated")
                conn.execute("SELECT set_config('app.current_user_id', %s, true)", (uid_c,))
                conn.execute("SELECT * FROM demo_invitations").fetchall()

        # User C cannot directly UPDATE privileged profile columns via SQL
        with self.assertRaises(Exception):
            with db.transaction() as conn:
                conn.execute("SET LOCAL ROLE campusconnect_authenticated")
                conn.execute("SELECT set_config('app.current_user_id', %s, true)", (uid_c,))
                conn.execute("UPDATE profiles SET role = 'ADMIN' WHERE id = %s", (uid_c,))


if __name__ == "__main__":
    unittest.main()
