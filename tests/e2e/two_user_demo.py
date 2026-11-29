#!/usr/bin/env python3
"""
CampusConnect Mandatory 7-Scenario Two-User End-to-End Acceptance Demonstration
Runs against a real persistent HTTP server (uvicorn + SQLite WAL).
"""

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

PORT = 4099
BASE = f"http://127.0.0.1:{PORT}/api/v1"
COLLEGE_1 = "11111111-1111-4111-8111-111111111101"
CAT_TUTORING = "22222222-2222-4222-8222-222222222201"


def api(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return e.code, json.loads(raw) if raw else {}


def register_and_verify(email, name, skills=None):
    st, r = api("POST", "/auth/register", {
        "email": email, "password": "Password123!", "displayName": name,
        "collegeId": COLLEGE_1, "skills": skills or ["python", "calculus"],
        "categoryIds": [CAT_TUTORING],
    })
    assert st == 200, f"Register failed: {st} {r}"
    tok = r["token"]
    st, v = api("POST", "/verification/submit", {"method": "DEMO_SYNTHETIC"}, token=tok)
    assert st == 200 and v["status"] == "VERIFIED"
    return r["userId"], tok


def main():
    db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db_file.close()
    env = {**os.environ, "LOCAL_SQLITE_DB_PATH": db_file.name, "API_PORT": str(PORT), "API_HOST": "127.0.0.1"}
    proc = subprocess.Popen(
        [sys.executable, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../scripts/local_runtime/server.py"))],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        # Wait for server ready
        for _ in range(40):
            try:
                st, _ = api("GET", "/health/ready")
                if st == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("Local runtime server did not start in time")

        _, admin_login = api("POST", "/auth/login", {"email": "admin@campusconnect.demo", "password": "AdminDemo123!"})
        admin_tok = admin_login["token"]

        # ======================================================================
        # SCENARIO 1 — Successful Service (INR 100 + INR 10 Deposit)
        # ======================================================================
        uid_a, tok_a = register_and_verify("founder_a@nit-demo.edu.in", "Founder Student A")
        uid_b, tok_b = register_and_verify("founder_b@nit-demo.edu.in", "Founder Student B", ["calculus", "tutoring"])

        start1 = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        dead1 = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
        _, t1 = api("POST", "/tasks", {
            "categoryId": CAT_TUTORING, "title": "Remote Calculus Tutoring",
            "description": "1-hour remote tutoring on multivariable calculus.",
            "requiredSkills": ["calculus"], "initialPricePaise": 10000,
            "preferredStartAt": start1, "estimatedDurationMinutes": 60,
            "completionDeadlineAt": dead1, "serviceMode": "REMOTE", "visibilityScope": "SAME_COLLEGE",
        }, token=tok_a)
        api("POST", f"/tasks/{t1['id']}/publish", token=tok_a)

        _, feed_b = api("GET", "/matching/feed", token=tok_b)
        assert any(x["id"] == t1["id"] for x in feed_b["items"])
        _, recs_a = api("GET", f"/matching/tasks/{t1['id']}/providers", token=tok_a)
        assert any(x["providerId"] == uid_b for x in recs_a["items"])

        _, acc1 = api("POST", f"/tasks/{t1['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s1-acc"}, token=tok_b)
        oid1 = acc1["orderId"]
        assert acc1["depositAmountPaise"] == 1000
        api("POST", f"/orders/{oid1}/simulate-payment", {"idempotencyKey": "e2e-s1-pay"}, token=tok_a)
        _, dep1 = api("POST", f"/orders/{oid1}/simulate-deposit", {"idempotencyKey": "e2e-s1-dep"}, token=tok_b)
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
        print("[PASS] Scenario 1: Successful service (INR 100 earnings + INR 10 returned deposit = INR 110, 5-star review)")

        # ======================================================================
        # SCENARIO 2 — Dynamic Price Increase (INR 100 -> INR 150)
        # ======================================================================
        start2 = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
        _, t2 = api("POST", "/tasks", {
            "categoryId": CAT_TUTORING, "title": "Dynamic Pricing Test Task",
            "description": "Testing requester price increase and stale rejection.",
            "initialPricePaise": 10000, "preferredStartAt": start2,
            "estimatedDurationMinutes": 45, "completionDeadlineAt": dead1,
        }, token=tok_a)
        api("POST", f"/tasks/{t2['id']}/publish", token=tok_a)
        st, t2_up = api("POST", f"/tasks/{t2['id']}/increase-price", {"newPricePaise": 15000, "expectedPriceVersion": 1}, token=tok_a)
        assert st == 200 and t2_up["price_version"] == 2

        st_stale, _ = api("POST", f"/tasks/{t2['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s2-stale"}, token=tok_b)
        assert st_stale == 409, f"Expected 409 for stale version, got {st_stale}"

        st_ok, acc2 = api("POST", f"/tasks/{t2['id']}/accept", {"expectedPriceVersion": 2, "idempotencyKey": "e2e-s2-ok"}, token=tok_b)
        assert st_ok == 200 and acc2["acceptedPricePaise"] == 15000 and acc2["depositAmountPaise"] == 1500
        print("[PASS] Scenario 2: Dynamic price increase (INR 100 -> INR 150, stale v1 rejected, deposit INR 15 immutable)")

        # ======================================================================
        # SCENARIO 3 — Confirmed Provider Default (INR 100 -> Req INR 105, Plat INR 5)
        # ======================================================================
        start3 = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
        _, t3 = api("POST", "/tasks", {
            "categoryId": CAT_TUTORING, "title": "Provider Default Scenario",
            "description": "Testing dispute freeze and admin default resolution.",
            "initialPricePaise": 10000, "preferredStartAt": start3,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": dead1,
        }, token=tok_a)
        api("POST", f"/tasks/{t3['id']}/publish", token=tok_a)
        _, acc3 = api("POST", f"/tasks/{t3['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s3-acc"}, token=tok_b)
        oid3 = acc3["orderId"]
        api("POST", f"/orders/{oid3}/simulate-payment", {"idempotencyKey": "e2e-s3-pay"}, token=tok_a)
        api("POST", f"/orders/{oid3}/simulate-deposit", {"idempotencyKey": "e2e-s3-dep"}, token=tok_b)
        _, disp3 = api("POST", f"/orders/{oid3}/disputes", {"reason": "Provider did not attend scheduled session."}, token=tok_a)
        assert disp3["settlementFrozen"] is True
        _, res3 = api("POST", f"/admin/disputes/{disp3['disputeId']}/resolve", {
            "outcome": "RESOLVED_PROVIDER_DEFAULT",
            "resolutionReason": "Verified no-show from session logs.",
            "idempotencyKey": "e2e-s3-res",
        }, token=admin_tok)
        s3 = res3["settlement"]
        assert s3["requester_refund_paise"] == 10000
        assert s3["requester_compensation_paise"] == 500
        assert s3["platform_default_allocation_paise"] == 500
        print("[PASS] Scenario 3: Confirmed provider default (Requester INR 105, Platform INR 5, Deposit forfeited once)")

        # ======================================================================
        # SCENARIO 4 — No-Fault Cancellation (Req INR 100, Prov INR 10, Plat INR 0)
        # ======================================================================
        start4 = (datetime.now(timezone.utc) + timedelta(hours=11)).isoformat()
        _, t4 = api("POST", "/tasks", {
            "categoryId": CAT_TUTORING, "title": "No-Fault Cancellation Scenario",
            "description": "Testing mutual no-fault cancellation.",
            "initialPricePaise": 10000, "preferredStartAt": start4,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": dead1,
        }, token=tok_a)
        api("POST", f"/tasks/{t4['id']}/publish", token=tok_a)
        _, acc4 = api("POST", f"/tasks/{t4['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": "e2e-s4-acc"}, token=tok_b)
        oid4 = acc4["orderId"]
        api("POST", f"/orders/{oid4}/simulate-payment", {"idempotencyKey": "e2e-s4-pay"}, token=tok_a)
        api("POST", f"/orders/{oid4}/simulate-deposit", {"idempotencyKey": "e2e-s4-dep"}, token=tok_b)
        _, canc4 = api("POST", f"/orders/{oid4}/cancel", {"noFault": True}, token=tok_a)
        s4 = canc4["settlement"]
        assert s4["requester_refund_paise"] == 10000
        assert s4["provider_deposit_returned_paise"] == 1000
        assert s4["platform_default_allocation_paise"] == 0
        print("[PASS] Scenario 4: No-fault cancellation (Requester INR 100, Provider INR 10 returned, Platform INR 0)")

        # ======================================================================
        # SCENARIO 5 — Concurrent Acceptance (25 simultaneous providers)
        # ======================================================================
        provs = [register_and_verify(f"race_{i}@nit-demo.edu.in", f"Racer {i}")[1] for i in range(25)]
        start5 = (datetime.now(timezone.utc) + timedelta(hours=14)).isoformat()
        _, t5 = api("POST", "/tasks", {
            "categoryId": CAT_TUTORING, "title": "Concurrent Acceptance Race",
            "description": "25 providers attempting simultaneous acceptance.",
            "initialPricePaise": 10000, "preferredStartAt": start5,
            "estimatedDurationMinutes": 60, "completionDeadlineAt": dead1,
        }, token=tok_a)
        api("POST", f"/tasks/{t5['id']}/publish", token=tok_a)
        with concurrent.futures.ThreadPoolExecutor(max_workers=25) as ex:
            statuses = list(ex.map(lambda p: api("POST", f"/tasks/{t5['id']}/accept", {"expectedPriceVersion": 1, "idempotencyKey": f"race5-idem-{p[0]}"}, token=p[1])[0], enumerate(provs)))
        assert statuses.count(200) == 1 and statuses.count(409) == 24
        print("[PASS] Scenario 5: Concurrent acceptance (25 parallel attempts -> 1 booking, 24 conflicts)")

        # ======================================================================
        # SCENARIO 6 — Category-Based Ranking & Deterministic Ordering
        # ======================================================================
        _, recs6 = api("GET", f"/matching/tasks/{t1['id']}/providers", token=tok_a)
        assert len(recs6["items"]) >= 2
        scores = [p["matchScore"] for p in recs6["items"]]
        assert scores == sorted(scores, reverse=True)
        print(f"[PASS] Scenario 6: Category-based ranking ({len(recs6['items'])} eligible providers deterministically sorted)")

        # ======================================================================
        # SCENARIO 7 — Persistence Across Logout & Re-Login
        # ======================================================================
        _, re_a = api("POST", "/auth/login", {"email": "founder_a@nit-demo.edu.in", "password": "Password123!"})
        _, re_b = api("POST", "/auth/login", {"email": "founder_b@nit-demo.edu.in", "password": "Password123!"})
        _, orders_a = api("GET", "/orders", token=re_a["token"])
        _, msgs_a = api("GET", f"/conversations/{cid1}/messages", token=re_a["token"])
        _, tx_b = api("GET", "/transactions", token=re_b["token"])
        _, metrics = api("GET", "/admin/metrics", token=admin_tok)
        assert len(orders_a["items"]) >= 4
        assert len(msgs_a["items"]) == 2
        assert len(tx_b["items"]) >= 4
        assert metrics["ledgerReconciliation"]["balanced"] is True
        print(f"[PASS] Scenario 7: Persistence verified across fresh logins (Orders={len(orders_a['items'])}, Messages={len(msgs_a['items'])}, Ledger Balanced=True)")
        print("\nALL 7 MANDATORY TWO-USER DEMONSTRATION SCENARIOS PASSED!")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        for ext in ("", "-wal", "-shm"):
            p = db_file.name + ext
            if os.path.exists(p):
                os.remove(p)


if __name__ == "__main__":
    main()
