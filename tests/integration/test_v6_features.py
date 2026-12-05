"""V6 feature integration tests: search/filters/sorting, image uploads, push delivery,
institutional email verification, password-reset email, auto-confirmation, hardened
cancellation rules and input validation — all against real PostgreSQL."""
from __future__ import annotations

import os
import re
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from fastapi.testclient import TestClient

TESTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from pg_test_helpers import TEST_INVITE_CODE, setup_fresh_postgres  # noqa: E402

# isort: split
from app.database import db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import email as email_service  # noqa: E402
from app.services import push as push_service  # noqa: E402
from app.workers.runner import run_once  # noqa: E402

COLLEGE_NIT = "11111111-1111-4111-8111-111111111101"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"
CAT_PROGRAMMING = "22222222-2222-4222-8222-222222222204"

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8cf"
    "c0f01f0005000201a5d3f3a80000000049454e44ae426082"
)


def _h(tok: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def _register(client: TestClient, email: str, name: str, verify: bool = True) -> Dict[str, Any]:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "displayName": name,
            "collegeId": COLLEGE_NIT,
            "inviteCode": TEST_INVITE_CODE,
            "skills": ["python", "calculus"],
            "categoryIds": [CAT_TUTORING, CAT_PROGRAMMING],
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    if verify:
        v = client.post("/api/v1/verification/submit", json={"method": "DEMO_SYNTHETIC"}, headers=_h(data["token"]))
        assert v.status_code == 200, v.text
    return data


def _create_open_task(client: TestClient, tok: str, title: str, desc: str, price: int, cat: str = CAT_TUTORING,
                      start_hours: int = 5) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    res = client.post(
        "/api/v1/tasks",
        json={
            "categoryId": cat,
            "title": title,
            "description": desc,
            "requiredSkills": ["calculus"],
            "initialPricePaise": price,
            "preferredStartAt": (now + timedelta(hours=start_hours)).isoformat(),
            "estimatedDurationMinutes": 60,
            "completionDeadlineAt": (now + timedelta(hours=start_hours + 24)).isoformat(),
            "categoryFields": {"subject": "Maths", "language": "Python"},
        },
        headers=_h(tok),
    )
    assert res.status_code == 200, res.text
    tid = res.json()["id"]
    pub = client.post(f"/api/v1/tasks/{tid}/publish", headers=_h(tok))
    assert pub.status_code == 200, pub.text
    return pub.json()


def _book(client: TestClient, req_tok: str, prov_tok: str, task: Dict[str, Any]) -> str:
    acc = client.post(
        f"/api/v1/tasks/{task['id']}/accept",
        json={"expectedPriceVersion": task["priceVersion"], "idempotencyKey": f"acc-{uuid.uuid4()}"},
        headers=_h(prov_tok),
    )
    assert acc.status_code == 200, acc.text
    oid = acc.json()["orderId"]
    assert client.post(f"/api/v1/orders/{oid}/simulate-payment",
                       json={"idempotencyKey": f"p-{uuid.uuid4()}", "acceptedTerms": True}, headers=_h(req_tok)).status_code == 200
    assert client.post(f"/api/v1/orders/{oid}/simulate-deposit",
                       json={"idempotencyKey": f"d-{uuid.uuid4()}", "acceptedTerms": True}, headers=_h(prov_tok)).status_code == 200
    return oid


class TestV6Features(unittest.TestCase):
    def setUp(self) -> None:
        setup_fresh_postgres()

    def test_search_filters_sorting_and_pagination(self) -> None:
        with TestClient(app) as c:
            req = _register(c, "req.search@nit-demo.edu.in", "Search Requester")
            prov = _register(c, "prov.search@nit-demo.edu.in", "Search Provider")
            _create_open_task(c, req["token"], "Linear algebra tutoring", "Eigenvalues and eigenvectors refresher.", 15000)
            _create_open_task(c, req["token"], "Calculus exam prep", "Integration by parts practice session.", 30000)
            _create_open_task(c, req["token"], "Python debugging help", "FastAPI app crashes on startup.", 9000,
                              cat=CAT_PROGRAMMING, start_hours=50)

            def feed(**params: Any) -> Dict[str, Any]:
                r = c.get("/api/v1/matching/feed", params=params, headers=_h(prov["token"]))
                assert r.status_code == 200, r.text
                return r.json()

            # Full-text search (word match) and partial-word ILIKE fallback
            self.assertEqual([t["title"] for t in feed(q="eigenvectors")["items"]], ["Linear algebra tutoring"])
            self.assertEqual([t["title"] for t in feed(q="integ")["items"]], ["Calculus exam prep"])
            # Category name and skill search
            self.assertEqual(len(feed(q="Programming")["items"]), 1)
            rel = feed(q="tutoring", sort="relevance")
            self.assertEqual(rel["sort"], "relevance")
            self.assertGreaterEqual(rel["items"][0]["searchRank"], 0)

            # Price sorts are SQL-ordered and exact
            prices = [t["currentPricePaise"] for t in feed(sort="highest_price")["items"]]
            self.assertEqual(prices, sorted(prices, reverse=True))
            prices = [t["currentPricePaise"] for t in feed(sort="lowest_price")["items"]]
            self.assertEqual(prices, sorted(prices))
            # Range + multi-category + time-window filters
            self.assertEqual(len(feed(minPricePaise=10000, maxPricePaise=20000)["items"]), 1)
            self.assertEqual(len(feed(categoryIds=[CAT_PROGRAMMING])["items"]), 1)
            self.assertEqual(len(feed(startsWithinHours=24)["items"]), 2)
            starts = [t["preferredStartAt"] for t in feed(sort="starting_soon")["items"]]
            self.assertEqual(starts, sorted(starts))
            # Facets
            fac = feed(includeFacets="true")["facets"]
            self.assertEqual(sum(f["count"] for f in fac["categories"]), 3)
            self.assertEqual(fac["minPricePaise"], 9000)
            # Validation
            bad = c.get("/api/v1/matching/feed", params={"minPricePaise": 500, "maxPricePaise": 100}, headers=_h(prov["token"]))
            self.assertEqual(bad.status_code, 400)
            self.assertEqual(c.get("/api/v1/matching/feed", params={"sort": "bogus"}, headers=_h(prov["token"])).status_code, 400)

            # Offset cursor pagination covers every item exactly once
            seen: List[str] = []
            cursor = None
            while True:
                params: Dict[str, Any] = {"limit": 1, "sort": "newest"}
                if cursor:
                    params["cursor"] = cursor
                page = feed(**params)
                seen.extend(t["id"] for t in page["items"])
                cursor = page["nextCursor"]
                if not cursor:
                    break
            self.assertEqual(len(seen), 3)
            self.assertEqual(len(set(seen)), 3)

            # Feed items carry requester identity for the UI
            item = feed()["items"][0]
            self.assertEqual(item["requesterName"], "Search Requester")
            self.assertNotIn("current_price_paise", item)  # camelCase-only payloads

    def test_image_uploads_avatar_and_task_photos(self) -> None:
        with TestClient(app) as c:
            u = _register(c, "img@nit-demo.edu.in", "Image User")
            other = _register(c, "other.img@nit-demo.edu.in", "Other User")
            r = c.post("/api/v1/users/me/avatar", content=PNG_1PX, headers={**_h(u["token"]), "Content-Type": "image/png"})
            self.assertEqual(r.status_code, 200, r.text)
            url = r.json()["avatarUrl"]
            self.assertTrue(url.endswith(".png"))
            media_path = url.split("/media/", 1)[1]
            self.assertEqual(c.get(f"/media/{media_path}").content, PNG_1PX)
            self.assertEqual(c.get("/api/v1/users/me", headers=_h(u["token"])).json()["avatarUrl"], url)

            # Non-images are rejected by magic bytes regardless of declared type
            bad = c.post("/api/v1/users/me/avatar", content=b"<html>nope</html>",
                         headers={**_h(u["token"]), "Content-Type": "image/png"})
            self.assertEqual(bad.status_code, 415)

            task = _create_open_task(c, u["token"], "Poster design help", "Need a poster for a tech fest event.", 20000)
            up = c.post(f"/api/v1/tasks/{task['id']}/photos", content=PNG_1PX, headers={**_h(u["token"]), "Content-Type": "image/png"})
            self.assertEqual(up.status_code, 200, up.text)
            photos = up.json()["photos"]
            self.assertEqual(len(photos), 1)
            denied = c.post(f"/api/v1/tasks/{task['id']}/photos", content=PNG_1PX,
                            headers={**_h(other["token"]), "Content-Type": "image/png"})
            self.assertEqual(denied.status_code, 403)
            detail = c.get(f"/api/v1/tasks/{task['id']}", headers=_h(other["token"])).json()
            self.assertEqual(detail["coverPhotoUrl"], photos[0]["url"])
            feed_item = c.get("/api/v1/matching/feed", headers=_h(other["token"])).json()["items"][0]
            self.assertEqual(feed_item["coverPhotoUrl"], photos[0]["url"])
            rm = c.delete(f"/api/v1/tasks/{task['id']}/photos/{photos[0]['id']}", headers=_h(u["token"]))
            self.assertEqual(rm.status_code, 200)
            self.assertEqual(rm.json()["photos"], [])
            self.assertEqual(c.delete("/api/v1/users/me/avatar", headers=_h(u["token"])).json()["avatarUrl"], None)

    def test_push_tokens_and_worker_delivery(self) -> None:
        sent: List[Dict[str, Any]] = []

        def fake_sender(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            sent.extend(messages)
            return [
                {"status": "error", "details": {"error": "DeviceNotRegistered"}} if m["to"].endswith("dead]")
                else {"status": "ok", "id": "t"}
                for m in messages
            ]

        push_service.set_sender_override(fake_sender)
        try:
            with TestClient(app) as c:
                req = _register(c, "push.req@nit-demo.edu.in", "Push Requester")
                prov = _register(c, "push.prov@nit-demo.edu.in", "Push Provider")
                self.assertEqual(
                    c.post("/api/v1/notifications/push-tokens", json={"token": "not-a-token-at-all"}, headers=_h(req["token"])).status_code,
                    400,
                )
                for tok in ("ExponentPushToken[live]", "ExponentPushToken[dead]"):
                    r = c.post("/api/v1/notifications/push-tokens", json={"token": tok, "platform": "android"}, headers=_h(req["token"]))
                    self.assertEqual(r.status_code, 200, r.text)
                task = _create_open_task(c, req["token"], "Statistics tutoring", "Hypothesis testing basics.", 12000)
                acc = c.post(f"/api/v1/tasks/{task['id']}/accept",
                             json={"expectedPriceVersion": 1, "idempotencyKey": f"a-{uuid.uuid4()}"}, headers=_h(prov["token"]))
                self.assertEqual(acc.status_code, 200)
                stats = run_once()
                self.assertGreaterEqual(stats["pushSent"], 1)
                self.assertTrue(any(m["title"] == "Request Accepted" for m in sent))
                with db.get_conn() as conn:
                    toks = [r["token"] for r in conn.execute("SELECT token FROM push_tokens").fetchall()]
                    status = conn.execute(
                        "SELECT push_status FROM notifications WHERE event_type = 'TASK_ACCEPTED'"
                    ).fetchone()
                    conn.commit()
                self.assertEqual(toks, ["ExponentPushToken[live]"])  # dead token pruned
                self.assertEqual(status["push_status"], "SENT")
                # Provider has no device -> push skipped, in-app still delivered
                with db.get_conn() as conn:
                    prov_status = conn.execute(
                        "SELECT push_status FROM notifications WHERE event_type = 'DEPOSIT_REQUIRED'"
                    ).fetchone()
                    conn.commit()
                self.assertEqual(prov_status["push_status"], "SKIPPED")
        finally:
            push_service.set_sender_override(None)

    def test_institutional_email_verification_and_password_reset_email(self) -> None:
        outbox: List[Any] = []
        email_service.capture_outbox(outbox)
        try:
            with TestClient(app) as c:
                u = _register(c, "student@gmail.com", "Email Student", verify=False)
                h = _h(u["token"])
                wrong = c.post("/api/v1/verification/email/start", json={"institutionalEmail": "me@other.edu"}, headers=h)
                self.assertEqual(wrong.status_code, 400)
                ok = c.post("/api/v1/verification/email/start", json={"institutionalEmail": "Student@NIT-demo.edu.in"}, headers=h)
                self.assertEqual(ok.status_code, 200, ok.text)
                self.assertEqual(c.get("/api/v1/users/me", headers=h).json()["verificationStatus"], "PENDING")
                code = re.search(r"\b(\d{6})\b", outbox[-1][2]).group(1)  # type: ignore[union-attr]
                bad_code = "000000" if code != "000000" else "111111"
                self.assertEqual(c.post("/api/v1/verification/email/confirm", json={"code": bad_code}, headers=h).status_code, 400)
                good = c.post("/api/v1/verification/email/confirm", json={"code": code}, headers=h)
                self.assertEqual(good.status_code, 200, good.text)
                self.assertEqual(good.json()["status"], "VERIFIED")
                # Verified users cannot regress their own status
                self.assertEqual(c.post("/api/v1/verification/submit", json={"method": "ADMIN_MANUAL"}, headers=h).status_code, 409)

                c.post("/api/v1/auth/password-reset/request", json={"email": "student@gmail.com"})
                reset_mail = outbox[-1]
                self.assertEqual(reset_mail[0], "student@gmail.com")
                raw = reset_mail[2].split("Your reset code is:\n\n", 1)[1].split("\n", 1)[0].strip()
                conf = c.post("/api/v1/auth/password-reset/confirm", json={"resetToken": raw, "newPassword": "NewPassword456!"})
                self.assertEqual(conf.status_code, 200, conf.text)
                login = c.post("/api/v1/auth/login", json={"email": "student@gmail.com", "password": "NewPassword456!"})
                self.assertEqual(login.status_code, 200)
                # Unknown emails get the same generic response and no mail
                n = len(outbox)
                self.assertEqual(c.post("/api/v1/auth/password-reset/request", json={"email": "ghost@x.com"}).status_code, 200)
                self.assertEqual(len(outbox), n)
        finally:
            email_service.capture_outbox(None)

    def test_auto_confirm_and_cancellation_rules(self) -> None:
        with TestClient(app) as c:
            req = _register(c, "ac.req@nit-demo.edu.in", "AC Requester")
            prov = _register(c, "ac.prov@nit-demo.edu.in", "AC Provider")

            # In-progress orders cannot be unwound penalty-free
            t1 = _create_open_task(c, req["token"], "Essay structure review", "Review my essay outline please.", 10000)
            o1 = _book(c, req["token"], prov["token"], t1)
            self.assertEqual(c.post(f"/api/v1/orders/{o1}/start", headers=_h(prov["token"])).status_code, 200)
            self.assertEqual(c.post(f"/api/v1/orders/{o1}/cancel", json={"noFault": True}, headers=_h(req["token"])).status_code, 409)
            self.assertEqual(c.post(f"/api/v1/orders/{o1}/cancel", json={"noFault": True}, headers=_h(prov["token"])).status_code, 409)
            withdraw = c.post(f"/api/v1/orders/{o1}/cancel", json={"noFault": False}, headers=_h(prov["token"]))
            self.assertEqual(withdraw.status_code, 200, withdraw.text)
            self.assertEqual(withdraw.json()["outcome"], "PROVIDER_DEFAULT")
            self.assertEqual(withdraw.json()["settlement"]["requesterCompensationPaise"], 500)

            # Silent requester: reminder at deadline, auto-confirmation after the grace period
            t2 = _create_open_task(c, req["token"], "Physics lab report help", "Formatting a lab report correctly.", 20000,
                                   start_hours=30)
            o2 = _book(c, req["token"], prov["token"], t2)
            c.post(f"/api/v1/orders/{o2}/start", headers=_h(prov["token"]))
            c.post(f"/api/v1/orders/{o2}/complete", json={"completionNotes": "Delivered the formatted report."}, headers=_h(prov["token"]))
            with db.transaction() as conn:
                conn.execute("UPDATE orders SET completion_review_deadline_at = NOW() - INTERVAL '25 hours' WHERE id = %s", (o2,))
            stats = run_once()
            self.assertEqual(stats["autoConfirmedOrders"], 1)
            order = c.get(f"/api/v1/orders/{o2}", headers=_h(prov["token"])).json()
            self.assertEqual(order["status"], "SETTLED")
            self.assertEqual(order["settlement"]["providerServiceEarningsPaise"], 20000)
            self.assertEqual(order["viewerRole"], "PROVIDER")
            self.assertEqual(order["requesterName"], "AC Requester")
            rec = c.get("/api/v1/admin/reconciliation", headers=_h(c.post("/api/v1/auth/login", json={
                "email": "admin@campusconnect.demo", "password": os.environ["DEMO_ADMIN_PASSWORD"]}).json()["token"]))
            self.assertTrue(rec.json()["balanced"])

    def test_input_validation_hardening(self) -> None:
        with TestClient(app) as c:
            u = _register(c, "val@nit-demo.edu.in", "Validation User")
            h = _h(u["token"])
            # Malformed UUIDs -> 400 (previously surfaced as 500)
            self.assertEqual(c.get("/api/v1/tasks/not-a-uuid", headers=h).status_code, 400)
            self.assertEqual(c.get("/api/v1/categories/xyz").status_code, 400)
            # PATCH /users/me model validation -> 422 (previously 500)
            self.assertEqual(c.patch("/api/v1/users/me", json={"displayName": "x"}, headers=h).status_code, 422)
            ok = c.patch("/api/v1/users/me", json={"bio": "Second-year CSE, loves teaching DSA."}, headers=h)
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["bio"], "Second-year CSE, loves teaching DSA.")
            self.assertEqual(c.patch("/api/v1/users/me", json={"avatarUrl": "http://evil"}, headers=h).status_code, 403)
            # JWT errors never leak decoder internals
            r = c.get("/api/v1/users/me", headers={"Authorization": "Bearer abc.def.ghi"})
            self.assertEqual(r.status_code, 401)
            self.assertIn("invalid token", r.json()["error"]["message"])
            # Health reports a single version source
            self.assertEqual(c.get("/api/v1/health").json()["version"], __import__("app").__version__)


if __name__ == "__main__":
    unittest.main()
