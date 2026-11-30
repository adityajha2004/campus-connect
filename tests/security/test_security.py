import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../scripts/local_runtime")))
import server  # noqa: E402
from app.core.security import create_jwt  # noqa: E402

COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
COLLEGE_2 = "11111111-1111-4111-8111-111111111102"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"


class TestSecurityControlsV3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        server.init_db(self.tmp.name)
        self.client = TestClient(server.app)
        admin_login = self.client.post("/api/v1/auth/login", json={"email": "admin@campusconnect.demo", "password": "AdminDemo123!"}).json()
        self.admin_hdr = {"Authorization": f"Bearer {admin_login['token']}"}
        self.bulk_invite = self.client.post("/api/v1/admin/invitations", json={"maxUses": 20, "expiresInHours": 24}, headers=self.admin_hdr).json()["code"]

    def tearDown(self):
        for ext in ("", "-wal", "-shm"):
            p = self.tmp.name + ext
            if os.path.exists(p):
                os.remove(p)

    def _mk_user(self, email, name, college_id=COLLEGE_1, verify=True, invite_code=None):
        r = self.client.post("/api/v1/auth/register", json={
            "email": email, "password": "Password123!", "displayName": name,
            "collegeId": college_id, "inviteCode": invite_code or self.bulk_invite,
        })
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        hdr = {"Authorization": f"Bearer {data['token']}"}
        if verify:
            self.client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=hdr)
        return data["userId"], hdr, data["refreshToken"]

    def test_p0_auth_and_invitation_regression_suite(self):
        # 1. Missing invitation rejected (403)
        r_miss = self.client.post("/api/v1/auth/register", json={
            "email": "noinv@nit-demo.edu.in", "password": "Password123!", "displayName": "No Inv", "collegeId": COLLEGE_1,
        })
        self.assertEqual(r_miss.status_code, 403)

        # 2. Incorrect invitation rejected (403)
        r_bad = self.client.post("/api/v1/auth/register", json={
            "email": "badinv@nit-demo.edu.in", "password": "Password123!", "displayName": "Bad Inv",
            "collegeId": COLLEGE_1, "inviteCode": "FAKE-CODE-999",
        })
        self.assertEqual(r_bad.status_code, 403)

        # 3. Single-use invitation succeeds once, then exhausted/reused fails (403)
        one_code = self.client.post("/api/v1/admin/invitations", json={"maxUses": 1, "expiresInHours": 24}, headers=self.admin_hdr).json()["code"]
        uid_1, hdr_1, ref_1 = self._mk_user("single1@nit-demo.edu.in", "Single One", invite_code=one_code)
        r_reuse = self.client.post("/api/v1/auth/register", json={
            "email": "single2@nit-demo.edu.in", "password": "Password123!", "displayName": "Single Two",
            "collegeId": COLLEGE_1, "inviteCode": one_code,
        })
        self.assertEqual(r_reuse.status_code, 403)

        # 4. Correct password succeeds; incorrect password & unknown account fail (401)
        self.assertEqual(self.client.post("/api/v1/auth/login", json={"email": "single1@nit-demo.edu.in", "password": "Password123!"}).status_code, 200)
        self.assertEqual(self.client.post("/api/v1/auth/login", json={"email": "single1@nit-demo.edu.in", "password": "WrongPassword!"}).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/login", json={"email": "nobody@nit-demo.edu.in", "password": "Password123!"}).status_code, 401)

        # 5. Refresh token issues fresh access token
        ref_res = self.client.post("/api/v1/auth/refresh", json={"refreshToken": ref_1})
        self.assertEqual(ref_res.status_code, 200)
        self.assertIn("token", ref_res.json())

        # 6. Expired token & invalid token rejected (401)
        expired_tok = create_jwt({"sub": uid_1, "role": "STUDENT"}, token_type="access", expires_sec=-10)
        self.assertEqual(self.client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {expired_tok}"}).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/users/me", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code, 401)

        # 7. Logout revokes active access token immediately (401 on reuse)
        self.assertEqual(self.client.post("/api/v1/auth/logout", headers=hdr_1).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/users/me", headers=hdr_1).status_code, 401)

        # 8. Disabled account rejected even with a valid unexpired token (403)
        uid_dis, hdr_dis, _ = self._mk_user("disableme@nit-demo.edu.in", "Disable Me")
        self.assertEqual(self.client.get("/api/v1/users/me", headers=hdr_dis).status_code, 200)
        self.assertEqual(self.client.post(f"/api/v1/admin/users/{uid_dis}/status", json={"isActive": False, "reason": "Test disable"}, headers=self.admin_hdr).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/users/me", headers=hdr_dis).status_code, 403)

    def test_visibility_privilege_and_cross_account_boundaries(self):
        self.assertEqual(self.client.get("/api/v1/users/me").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/admin/metrics").status_code, 401)

        uid_a, hdr_a, _ = self._mk_user("sec_a@nit-demo.edu.in", "Sec A", COLLEGE_1)
        _, hdr_b, _ = self._mk_user("sec_b@nit-demo.edu.in", "Sec B", COLLEGE_1)
        _, hdr_other_col, _ = self._mk_user("other@rsdc-demo.edu.in", "Other College", COLLEGE_2)

        # Unauthorized role & verification self-escalation rejected (403)
        self.assertEqual(self.client.get("/api/v1/admin/metrics", headers=hdr_a).status_code, 403)
        self.assertEqual(self.client.patch("/api/v1/users/me", json={"role": "ADMIN"}, headers=hdr_a).status_code, 403)
        self.assertEqual(self.client.patch("/api/v1/users/me", json={"verificationStatus": "VERIFIED"}, headers=hdr_a).status_code, 403)

        # Public profile must NOT expose private email
        pub_prof = self.client.get(f"/api/v1/users/{uid_a}/public-profile", headers=hdr_b).json()
        self.assertNotIn("email", pub_prof)
        self.assertNotIn("password_hash", pub_prof)

        # SAME_COLLEGE task cannot be accessed or accepted by student from another college even if ID is known!
        start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        deadline = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        t = self.client.post("/api/v1/tasks", json={
            "categoryId": CAT_TUTORING, "title": "College-Scoped Tutoring",
            "description": "Same-college visibility test task.",
            "initialPricePaise": 10000, "preferredStartAt": start,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": deadline,
            "visibilityScope": "SAME_COLLEGE",
        }, headers=hdr_a).json()
        self.client.post(f"/api/v1/tasks/{t['id']}/publish", headers=hdr_a)

        self.assertEqual(self.client.get(f"/api/v1/tasks/{t['id']}", headers=hdr_other_col).status_code, 403)
        self.assertEqual(self.client.post(f"/api/v1/tasks/{t['id']}/accept", json={"expectedPriceVersion": 1, "idempotencyKey": "xcol-acc-1"}, headers=hdr_other_col).status_code, 403)


if __name__ == "__main__":
    unittest.main()
