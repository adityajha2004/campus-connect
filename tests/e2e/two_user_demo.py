#!/usr/bin/env python3
"""
CampusConnect V5.0 Mandatory 10-Scenario Two-User End-to-End Acceptance Demonstration.
Runs against the live FastAPI modular monolith (Uvicorn) backed by PostgreSQL + worker.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

TESTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from pg_test_helpers import setup_fresh_postgres  # noqa: E402

# isort: split
from app.database import db  # noqa: E402
from app.workers.runner import run_once  # noqa: E402

PORT = int(os.getenv("E2E_API_PORT", "4099"))
BASE = f"http://127.0.0.1:{PORT}/api/v1"
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
API_DIR = os.path.join(ROOT_DIR, "apps/api")

COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"


def api(method: str, path: str, body=None, token: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return e.code, json.loads(raw) if raw else {}


def register_and_verify(email: str, name: str, invite_code: str, skills=None):
    st, r = api(
        "POST",
        "/auth/register",
        {
            "email": email,
            "password": "Password123!",
            "displayName": name,
            "collegeId": COLLEGE_1,
            "inviteCode": invite_code,
            "skills": skills or ["python", "calculus"],
            "categoryIds": [CAT_TUTORING],
        },
    )
    assert st == 200, f"Register failed: {st} {r}"
    tok = r["token"]
    st, v = api("POST", "/verification/submit", {"method": "DEMO_SYNTHETIC"}, token=tok)
    assert st == 200 and v["status"] == "VERIFIED", f"Verify failed: {st} {v}"
    return r["userId"], tok


def start_uvicorn() -> subprocess.Popen:
    env = {
        **os.environ,
        "APP_ENV": "test",
        "DEMO_MODE": "true",
        "ALLOW_SYNTHETIC_VERIFICATION": "true",
        "SIMULATED_PAYMENTS_ONLY": "true",
        "DEMO_ADMIN_PASSWORD": os.environ["DEMO_ADMIN_PASSWORD"],
        "DEMO_INVITE_CODE": os.environ["DEMO_INVITE_CODE"],
        "DATABASE_URL": os.environ["DATABASE_URL"],
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            API_DIR,
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        try:
            st, data = api("GET", "/health/ready")
            if st == 200 and data.get("database") == "postgresql":
                return proc
        except Exception:
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("FastAPI Uvicorn PostgreSQL server did not become ready in time")


def main() -> None:
    setup_fresh_postgres()
    proc = start_uvicorn()
    try:
        st, admin_login = api(
            "POST",
            "/auth/login",
            {"email": "admin@campusconnect.demo", "password": os.environ["DEMO_ADMIN_PASSWORD"]},
        )
        assert st == 200, f"Admin login failed: {st} {admin_login}"
        admin_tok = admin_login["token"]
        st, inv = api("POST", "/admin/invitations", {"maxUses": 100, "expiresInHours": 24}, token=admin_tok)
        assert st == 200, inv
        invite_code = inv["code"]

        # Scenario A — Complete Successful Service (INR 100 + INR 10 Deposit)
        uid_a, tok_a = register_and_verify("founder_a@nit-demo.edu.in", "Founder Student A", invite_code)
        uid_b, tok_b = register_and_verify(
            "founder_b@nit-demo.edu.in", "Founder Student B", invite_code, ["calculus", "tutoring"]
        )
        # Allow provider B to hold up to 5 concurrent bookings for multi-scenario demonstration
        api("PATCH", "/users/me", {"maxConcurrentCommitments": 5}, token=tok_b)

        start1 = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        dead1 = (datetime.now(timezone.utc) + timedelta(hours=48)).isoformat()
        st, t1 = api(
            "POST",
            "/tasks",
            {
                "categoryId": CAT_TUTORING,
                "title": "Remote Calculus Tutoring",
                "description": "1-hour remote tutoring on multivariable calculus.",
                "requiredSkills": ["calculus"],
                "initialPricePaise": 10000,
                "preferredStartAt": start1,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": dead1,
                "serviceMode": "REMOTE",
                "visibilityScope": "SAME_COLLEGE",
                "categoryFields": {"subject": "Multivariable Calculus"},
            },
            token=tok_a,
        )
        assert st == 200, t1
        api("POST", f"/tasks/{t1['id']}/publish", token=tok_a)

        _, feed_b = api("GET", "/matching/feed", token=tok_b)
        assert any(x["id"] == t1["id"] for x in feed_b["items"])
        _, recs_a = api("GET", f"/matching/tasks/{t1['id']}/providers", token=tok_a)
        assert any(x["providerId"] == uid_b for x in recs_a["items"])

        st, acc1 = api(
            "POST",
            f"/tasks/{t1['id']}/accept",
            {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s1-acc"},
            token=tok_b,
        )
        assert st == 200, acc1
        oid1 = acc1["orderId"]
        assert acc1["depositAmountPaise"] == 1000
        api("POST", f"/orders/{oid1}/simulate-payment", {"idempotencyKey": "e2e-s1-pay", "acceptedTerms": True}, token=tok_a)
        _, dep1 = api("POST", f"/orders/{oid1}/simulate-deposit", {"idempotencyKey": "e2e-s1-dep", "acceptedTerms": True}, token=tok_b)
        assert dep1["orderActivated"] is True

        _, o1 = api("GET", f"/orders/{oid1}", token=tok_a)
        cid1 = o1["conversationId"]
        api("POST", f"/conversations/{cid1}/messages", {"clientMessageId": "s1-m1", "body": "Hi Student B, ready at 5pm!"}, token=tok_a)
        api("POST", f"/conversations/{cid1}/messages", {"clientMessageId": "s1-m2", "body": "Confirmed, see you then!"}, token=tok_b)

        api("POST", f"/orders/{oid1}/start", token=tok_b)
        api("POST", f"/orders/{oid1}/complete", {"completionNotes": "Completed all calculus exercises."}, token=tok_b)
        _, conf1 = api("POST", f"/orders/{oid1}/confirm", token=tok_a)
        assert conf1["status"] == "SETTLED"
        assert conf1["settlement"]["provider_service_earnings_paise"] == 10000
        assert conf1["settlement"]["provider_deposit_returned_paise"] == 1000

        api("POST", "/reviews", {"orderId": oid1, "rating": 5, "comment": "Excellent remote tutoring!"}, token=tok_a)
        _, rep_b = api("GET", f"/users/{uid_b}/reputation", token=tok_a)
        assert rep_b["categories"][0]["avg_rating"] == 5.0
        print("[PASS] Scenario A: Complete successful service (INR 100 + INR 10 deposit, messaging, settlement, review)")

        # Scenario B — Dynamic Price Increase
        start2 = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
        _, t2 = api(
            "POST",
            "/tasks",
            {
                "categoryId": CAT_TUTORING,
                "title": "Dynamic Pricing Test Task",
                "description": "Testing requester price increase and stale rejection.",
                "initialPricePaise": 10000,
                "preferredStartAt": start2,
                "estimatedDurationMinutes": 45,
                "completionDeadlineAt": dead1,
                "categoryFields": {"subject": "Linear Algebra"},
            },
            token=tok_a,
        )
        api("POST", f"/tasks/{t2['id']}/publish", token=tok_a)
        st, t2_up = api("POST", f"/tasks/{t2['id']}/increase-price", {"newPricePaise": 15000, "expectedPriceVersion": 1}, token=tok_a)
        assert st == 200 and t2_up["price_version"] == 2
        st_stale, _ = api("POST", f"/tasks/{t2['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s2-stale"}, token=tok_b)
        assert st_stale == 409
        st_ok, acc2 = api("POST", f"/tasks/{t2['id']}/accept", {"expectedPriceVersion": 2, "idempotencyKey": "e2e-s2-ok"}, token=tok_b)
        assert st_ok == 200 and acc2["acceptedPricePaise"] == 15000 and acc2["depositAmountPaise"] == 1500
        print("[PASS] Scenario B: Dynamic pricing (INR 100 -> INR 150, stale v1 rejected, deposit INR 15 immutable)")

        # Scenario C — Confirmed Provider Default
        start3 = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
        _, t3 = api(
            "POST",
            "/tasks",
            {
                "categoryId": CAT_TUTORING,
                "title": "Provider Default Scenario",
                "description": "Testing dispute freeze and admin default resolution.",
                "initialPricePaise": 10000,
                "preferredStartAt": start3,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": dead1,
                "categoryFields": {"subject": "Physics"},
            },
            token=tok_a,
        )
        api("POST", f"/tasks/{t3['id']}/publish", token=tok_a)
        _, acc3 = api("POST", f"/tasks/{t3['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s3-acc"}, token=tok_b)
        oid3 = acc3["orderId"]
        api("POST", f"/orders/{oid3}/simulate-payment", {"idempotencyKey": "e2e-s3-pay", "acceptedTerms": True}, token=tok_a)
        api("POST", f"/orders/{oid3}/simulate-deposit", {"idempotencyKey": "e2e-s3-dep", "acceptedTerms": True}, token=tok_b)
        _, disp3 = api("POST", f"/orders/{oid3}/disputes", {"reason": "Provider did not attend scheduled session."}, token=tok_a)
        assert disp3["settlementFrozen"] is True
        _, res3 = api(
            "POST",
            f"/admin/disputes/{disp3['disputeId']}/resolve",
            {
                "outcome": "RESOLVED_PROVIDER_DEFAULT",
                "resolutionReason": "Verified no-show from session logs.",
                "idempotencyKey": "e2e-s3-res",
            },
            token=admin_tok,
        )
        s3 = res3["settlement"]
        assert s3["requester_refund_paise"] == 10000 and s3["requester_compensation_paise"] == 500 and s3["platform_default_allocation_paise"] == 500
        print("[PASS] Scenario C: Confirmed provider default (Requester INR 105, Platform INR 5)")

        # Scenario D — No-Fault Cancellation
        start4 = (datetime.now(timezone.utc) + timedelta(hours=11)).isoformat()
        _, t4 = api(
            "POST",
            "/tasks",
            {
                "categoryId": CAT_TUTORING,
                "title": "No-Fault Cancellation Scenario",
                "description": "Testing mutual no-fault cancellation.",
                "initialPricePaise": 10000,
                "preferredStartAt": start4,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": dead1,
                "categoryFields": {"subject": "Chemistry"},
            },
            token=tok_a,
        )
        api("POST", f"/tasks/{t4['id']}/publish", token=tok_a)
        _, acc4 = api("POST", f"/tasks/{t4['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s4-acc"}, token=tok_b)
        oid4 = acc4["orderId"]
        st_pay4, pay4 = api(
            "POST", f"/orders/{oid4}/simulate-payment", {"idempotencyKey": "e2e-s4-pay", "acceptedTerms": True}, token=tok_a
        )
        assert st_pay4 == 200, f"Scenario D payment commitment failed: {st_pay4} {pay4}"
        st_dep4, dep4 = api(
            "POST", f"/orders/{oid4}/simulate-deposit", {"idempotencyKey": "e2e-s4-dep", "acceptedTerms": True}, token=tok_b
        )
        assert st_dep4 == 200 and dep4["orderActivated"] is True, f"Scenario D deposit commitment failed: {st_dep4} {dep4}"
        st_canc4, canc4 = api("POST", f"/orders/{oid4}/cancel", {"noFault": True}, token=tok_a)
        assert st_canc4 == 200, f"Scenario D no-fault cancellation failed: {st_canc4} {canc4}"
        s4 = canc4["settlement"]
        assert s4["requester_refund_paise"] == 10000 and s4["provider_deposit_returned_paise"] == 1000 and s4["platform_default_allocation_paise"] == 0
        print("[PASS] Scenario D: No-fault cancellation (Full refunds, INR 0 platform allocation)")

        # Scenario E & F — Partial Commitment + Automatic Expiration + Late Commitment Rejection
        start_exp = (datetime.now(timezone.utc) + timedelta(hours=14)).isoformat()
        _, t_exp = api(
            "POST",
            "/tasks",
            {
                "categoryId": CAT_TUTORING,
                "title": "Automatic Expiration Scenario",
                "description": "Testing partial commitment release and automatic expiry.",
                "initialPricePaise": 10000,
                "preferredStartAt": start_exp,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": dead1,
                "categoryFields": {"subject": "Statistics"},
            },
            token=tok_a,
        )
        api("POST", f"/tasks/{t_exp['id']}/publish", token=tok_a)
        _, acc_exp = api("POST", f"/tasks/{t_exp['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-exp-acc"}, token=tok_b)
        oid_exp = acc_exp["orderId"]
        api("POST", f"/orders/{oid_exp}/simulate-payment", {"idempotencyKey": "e2e-exp-pay", "acceptedTerms": True}, token=tok_a)
        with db.transaction() as conn:
            conn.execute("UPDATE orders SET reservation_expires_at = NOW() - INTERVAL '1 minute' WHERE id = %s", (oid_exp,))
        st_late, _ = api("POST", f"/orders/{oid_exp}/simulate-deposit", {"idempotencyKey": "e2e-exp-late", "acceptedTerms": True}, token=tok_b)
        assert st_late == 409
        w_res = run_once()
        assert w_res["expiredOrders"] == 1 and w_res["reopenedTasks"] == 1
        _, sum_exp = api("GET", f"/orders/{oid_exp}/financial-summary", token=tok_a)
        assert sum_exp["remainingHeldPaise"] == 0 and sum_exp["conservationVerified"] is True
        print("[PASS] Scenarios E & F: Partial commitment release, late commitment rejection & automatic worker expiration")

        # Scenario G — 25-Way Concurrent Acceptance
        provs = [register_and_verify(f"race_{i}@nit-demo.edu.in", f"Racer {i}", invite_code)[1] for i in range(25)]
        start5 = (datetime.now(timezone.utc) + timedelta(hours=18)).isoformat()
        _, t5 = api(
            "POST",
            "/tasks",
            {
                "categoryId": CAT_TUTORING,
                "title": "Concurrent Acceptance Race",
                "description": "25 providers attempting simultaneous acceptance.",
                "initialPricePaise": 10000,
                "preferredStartAt": start5,
                "estimatedDurationMinutes": 60,
                "completionDeadlineAt": dead1,
                "categoryFields": {"subject": "Algorithms"},
            },
            token=tok_a,
        )
        api("POST", f"/tasks/{t5['id']}/publish", token=tok_a)
        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
            statuses = list(
                ex.map(
                    lambda p: api(
                        "POST",
                        f"/tasks/{t5['id']}/accept",
                        {"expectedPriceVersion": 1, "idempotencyKey": f"race5-idem-{p[0]}"},
                        token=p[1],
                    )[0],
                    enumerate(provs),
                )
            )
        assert statuses.count(200) == 1 and statuses.count(409) == 24
        print("[PASS] Scenario G: 25-way concurrent acceptance -> 1 booking, 24 conflicts")

        # Scenario H & I — Security Boundary & Realtime Catchup Recovery
        st_unauth, _ = api("GET", f"/orders/{oid1}", token=provs[0])
        assert st_unauth == 403
        st_catch, catch = api("GET", "/realtime/events/catchup?sinceSeq=0", token=tok_b)
        assert st_catch == 200 and len(catch["items"]) >= 3
        print("[PASS] Scenarios H & I: Cross-account rejection (403) & authorized realtime catchup recovery")

        # Scenario J — Persistence Across Full Backend Process Restart
        proc.terminate()
        proc.wait(timeout=10)
        proc = start_uvicorn()

        _, re_a = api("POST", "/auth/login", {"email": "founder_a@nit-demo.edu.in", "password": "Password123!"})
        _, re_b = api("POST", "/auth/login", {"email": "founder_b@nit-demo.edu.in", "password": "Password123!"})
        _, orders_a = api("GET", "/orders", token=re_a["token"])
        _, msgs_a = api("GET", f"/conversations/{cid1}/messages", token=re_a["token"])
        _, tx_b = api("GET", "/transactions", token=re_b["token"])
        _, metrics = api("GET", "/admin/metrics", token=admin_tok)
        assert len(orders_a["items"]) >= 5 and len(msgs_a["items"]) == 2 and len(tx_b["items"]) >= 4
        assert metrics["ledgerReconciliation"]["balanced"] is True
        print(
            f"[PASS] Scenario J: PostgreSQL persistence across Uvicorn restart verified "
            f"(Orders={len(orders_a['items'])}, Messages={len(msgs_a['items'])}, Balanced=True)"
        )
        print("\nALL 10 MANDATORY TWO-USER POSTGRESQL E2E SCENARIOS PASSED (V5.0)!")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
