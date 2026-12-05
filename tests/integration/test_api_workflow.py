"""End-to-end PostgreSQL API integration tests across CampusConnect domain workflows."""
from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Tuple

from fastapi.testclient import TestClient

TESTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

from pg_test_helpers import TEST_INVITE_CODE, setup_fresh_postgres  # noqa: E402

# isort: split
from app.database import db  # noqa: E402
from app.main import app  # noqa: E402
from app.workers.runner import run_once  # noqa: E402

COLLEGE_NIT = "11111111-1111-4111-8111-111111111101"  # New Delhi
COLLEGE_RSDC = "11111111-1111-4111-8111-111111111102"  # New Delhi
COLLEGE_CCSA = "11111111-1111-4111-8111-111111111103"  # Bengaluru

CAT_TUTORING = "22222222-2222-4222-8222-222222222201"
CAT_PROGRAMMING = "22222222-2222-4222-8222-222222222204"
CAT_INPERSON_EVENT = "22222222-2222-4222-8222-222222222209"


def _auth_header(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _future_window(start_hours: int = 4, duration_hours: int = 4) -> Tuple[str, str]:
    now = datetime.now(timezone.utc)
    return (
        (now + timedelta(hours=start_hours)).isoformat(),
        (now + timedelta(hours=start_hours + duration_hours)).isoformat(),
    )


def _register_and_verify(
    client: TestClient,
    *,
    email: str,
    name: str,
    college_id: str,
    invite_code: str = TEST_INVITE_CODE,
    skills: list[str] | None = None,
    category_ids: list[str] | None = None,
) -> Dict[str, Any]:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123!",
            "displayName": name,
            "collegeId": college_id,
            "department": "Computer Science",
            "graduationYear": 2027,
            "inviteCode": invite_code,
            "skills": skills or ["python", "fastapi"],
            "categoryIds": category_ids or [CAT_TUTORING, CAT_PROGRAMMING],
        },
    )
    assert res.status_code == 200, res.text
    data = res.json()
    ver = client.post(
        "/api/v1/verification/submit",
        json={"method": "DEMO_SYNTHETIC"},
        headers=_auth_header(data["token"]),
    )
    assert ver.status_code == 200, ver.text
    assert ver.json()["status"] == "VERIFIED"
    return data


def _login_admin(client: TestClient) -> str:
    res = client.post(
        "/api/v1/auth/login",
        json={
            "email": "admin@campusconnect.demo",
            "password": os.environ["DEMO_ADMIN_PASSWORD"],
        },
    )
    assert res.status_code == 200, res.text
    return res.json()["token"]


class TestWorkflowIntegration(unittest.TestCase):
    def test_readiness_and_core_marketplace_lifecycle(self) -> None:
        setup_fresh_postgres()
        with TestClient(app) as client:
            ready = client.get("/api/v1/health/ready")
            assert ready.status_code == 200, ready.text
            ready_json = ready.json()
            assert ready_json["status"] == "ready"
            assert ready_json["database"] == "postgresql"
            latest_file = sorted(p.name for p in (Path(__file__).resolve().parents[2] / "supabase" / "migrations").glob("*.sql"))[-1]
            assert ready_json["latestMigration"] == latest_file

            req_user = _register_and_verify(
                client,
                email="req.workflow@nit-demo.edu.example",
                name="Aarav Req",
                college_id=COLLEGE_NIT,
            )
            prov_user = _register_and_verify(
                client,
                email="prov.workflow@rsdc-demo.edu.example",
                name="Diya Prov",
                college_id=COLLEGE_RSDC,
                skills=["python", "algorithms", "debugging"],
            )

            # Schedule duration exceeding deadline window must fail validation
            start_iso, deadline_iso = _future_window(3, 1)
            bad_sched = client.post(
                "/api/v1/tasks",
                json={
                    "categoryId": CAT_TUTORING,
                    "title": "Invalid duration exceeds deadline",
                    "description": "Duration is longer than available time before deadline.",
                    "requiredSkills": ["python"],
                    "initialPricePaise": 25000,
                    "preferredStartAt": start_iso,
                    "estimatedDurationMinutes": 120,
                    "completionDeadlineAt": deadline_iso,
                    "serviceMode": "REMOTE",
                    "visibilityScope": "CITY_WIDE",
                    "categoryFields": {"subject": "Calculus"},
                },
                headers=_auth_header(req_user["token"]),
            )
            assert bad_sched.status_code in (400, 422), bad_sched.text

            # Category required fields: CAT_PROGRAMMING requires 'language'
            ok_start, ok_deadline = _future_window(4, 6)
            missing_field = client.post(
                "/api/v1/tasks",
                json={
                    "categoryId": CAT_PROGRAMMING,
                    "title": "Debug Python FastAPI async worker",
                    "description": "Help trace async connection leaks and write tests.",
                    "requiredSkills": ["python"],
                    "initialPricePaise": 30000,
                    "preferredStartAt": ok_start,
                    "estimatedDurationMinutes": 90,
                    "completionDeadlineAt": ok_deadline,
                    "serviceMode": "REMOTE",
                    "visibilityScope": "CITY_WIDE",
                    "categoryFields": {},
                },
                headers=_auth_header(req_user["token"]),
            )
            assert missing_field.status_code in (400, 422), missing_field.text

            # Valid DRAFT -> EDIT -> PUBLISH flow
            draft = client.post(
                "/api/v1/tasks",
                json={
                    "categoryId": CAT_PROGRAMMING,
                    "title": "Initial Draft Title",
                    "description": "Draft description before final edits are saved.",
                    "requiredSkills": ["python"],
                    "initialPricePaise": 30000,
                    "preferredStartAt": ok_start,
                    "estimatedDurationMinutes": 90,
                    "completionDeadlineAt": ok_deadline,
                    "serviceMode": "REMOTE",
                    "visibilityScope": "CITY_WIDE",
                    "categoryFields": {"language": "Python"},
                },
                headers=_auth_header(req_user["token"]),
            )
            assert draft.status_code == 200, draft.text
            task_id = draft.json()["id"]
            assert draft.json()["status"] == "DRAFT"

            edited = client.patch(
                f"/api/v1/tasks/{task_id}",
                json={"title": "Refactor FastAPI PostgreSQL Worker"},
                headers=_auth_header(req_user["token"]),
            )
            assert edited.status_code == 200, edited.text
            assert edited.json()["title"] == "Refactor FastAPI PostgreSQL Worker"

            pub = client.post(
                f"/api/v1/tasks/{task_id}/publish",
                headers=_auth_header(req_user["token"]),
            )
            assert pub.status_code == 200, pub.text
            assert pub.json()["status"] == "OPEN"

            # Stale priceVersion increase fails with 409, valid succeeds and logs price history
            stale_bump = client.post(
                f"/api/v1/tasks/{task_id}/increase-price",
                json={"newPricePaise": 40000, "expectedPriceVersion": 99},
                headers=_auth_header(req_user["token"]),
            )
            assert stale_bump.status_code == 409

            bump = client.post(
                f"/api/v1/tasks/{task_id}/increase-price",
                json={"newPricePaise": 45000, "expectedPriceVersion": 1},
                headers=_auth_header(req_user["token"]),
            )
            assert bump.status_code == 200, bump.text
            assert bump.json()["priceVersion"] == 2
            assert bump.json()["currentPricePaise"] == 45000

            hist = client.get(
                f"/api/v1/tasks/{task_id}/price-history",
                headers=_auth_header(req_user["token"]),
            )
            assert hist.status_code == 200
            assert len(hist.json()["items"]) == 1
            assert hist.json()["items"][0]["previousPricePaise"] == 30000
            assert hist.json()["items"][0]["newPricePaise"] == 45000

            # Provider recommendations + explicit invitation
            recs = client.get(
                f"/api/v1/matching/tasks/{task_id}/providers",
                headers=_auth_header(req_user["token"]),
            )
            assert recs.status_code == 200, recs.text
            rec_ids = [item["providerId"] for item in recs.json()["items"]]
            assert prov_user["userId"] in rec_ids

            inv = client.post(
                f"/api/v1/tasks/{task_id}/invitations",
                json={"providerId": prov_user["userId"]},
                headers=_auth_header(req_user["token"]),
            )
            assert inv.status_code == 200, inv.text

            # Accept -> dual commitments -> start -> complete -> confirm -> review
            accept = client.post(
                f"/api/v1/tasks/{task_id}/accept",
                json={"expectedPriceVersion": 2, "idempotencyKey": f"acc-{uuid.uuid4()}"},
                headers=_auth_header(prov_user["token"]),
            )
            assert accept.status_code == 200, accept.text
            order_id = accept.json()["orderId"]
            assert accept.json()["acceptedPricePaise"] == 45000

            pay = client.post(
                f"/api/v1/orders/{order_id}/simulate-payment",
                json={"idempotencyKey": f"pay-{uuid.uuid4()}", "acceptedTerms": True},
                headers=_auth_header(req_user["token"]),
            )
            assert pay.status_code == 200, pay.text
            dep = client.post(
                f"/api/v1/orders/{order_id}/simulate-deposit",
                json={"idempotencyKey": f"dep-{uuid.uuid4()}", "acceptedTerms": True},
                headers=_auth_header(prov_user["token"]),
            )
            assert dep.status_code == 200, dep.text
            assert dep.json()["orderActivated"] is True

            start_res = client.post(
                f"/api/v1/orders/{order_id}/start",
                headers=_auth_header(prov_user["token"]),
            )
            assert start_res.status_code == 200 and start_res.json()["status"] == "IN_PROGRESS"

            comp = client.post(
                f"/api/v1/orders/{order_id}/complete",
                json={"completionNotes": "Submitted clean PR and walkthrough."},
                headers=_auth_header(prov_user["token"]),
            )
            assert comp.status_code == 200 and comp.json()["status"] == "COMPLETION_SUBMITTED"

            conf = client.post(
                f"/api/v1/orders/{order_id}/confirm",
                json={"idempotencyKey": f"conf-{uuid.uuid4()}"},
                headers=_auth_header(req_user["token"]),
            )
            assert conf.status_code == 200 and conf.json()["status"] == "SETTLED"

            rev = client.post(
                "/api/v1/reviews",
                json={"orderId": order_id, "rating": 5, "comment": "Very thorough mentor!"},
                headers=_auth_header(req_user["token"]),
            )
            assert rev.status_code == 200, rev.text

            rep = client.get(
                f"/api/v1/users/{prov_user['userId']}/reputation",
                headers=_auth_header(req_user["token"]),
            )
            assert rep.status_code == 200
            assert rep.json()["overall"]["totalCompletedOrders"] == 1
            assert rep.json()["overall"]["overallReviewCount"] == 1

        # Verify persistence across a fresh DB connection pool and fresh TestClient
        db.reset_pool()
        with TestClient(app) as client2:
            login_res = client2.post(
                "/api/v1/auth/login",
                json={"email": "prov.workflow@rsdc-demo.edu.example", "password": "Password123!"},
            )
            assert login_res.status_code == 200
            orders_res = client2.get(
                "/api/v1/orders",
                headers=_auth_header(login_res.json()["token"]),
            )
            assert orders_res.status_code == 200
            assert any(o["id"] == order_id and o["status"] == "SETTLED" for o in orders_res.json()["items"])

    def test_visibility_scopes_blocks_availability_and_pagination(self) -> None:
        setup_fresh_postgres()
        with TestClient(app) as client:
            req = _register_and_verify(
                client,
                email="vis.req@nit-demo.edu.example",
                name="Req NIT",
                college_id=COLLEGE_NIT,
            )
            prov_nit = _register_and_verify(
                client,
                email="vis.nit@nit-demo.edu.example",
                name="Prov NIT",
                college_id=COLLEGE_NIT,
            )
            prov_rsdc = _register_and_verify(
                client,
                email="vis.rsdc@rsdc-demo.edu.example",
                name="Prov RSDC",
                college_id=COLLEGE_RSDC,
            )
            prov_ccsa = _register_and_verify(
                client,
                email="vis.ccsa@ccsa-demo.edu.example",
                name="Prov CCSA",
                college_id=COLLEGE_CCSA,
            )

            # Restrict prov_ccsa to REMOTE_ONLY, verify in-person task excluded from invitations
            avail_patch = client.patch(
                "/api/v1/users/me/availability",
                json={"availabilityStatus": "REMOTE_ONLY", "maxConcurrentCommitments": 1},
                headers=_auth_header(prov_ccsa["token"]),
            )
            assert avail_patch.status_code == 200

            s, d = _future_window(10, 4)
            created_ids: list[str] = []
            for idx, (scope, selected) in enumerate(
                [
                    ("SAME_COLLEGE", []),
                    ("SELECTED_COLLEGES", [COLLEGE_CCSA]),
                    ("CITY_WIDE", []),
                    ("ALL_SUPPORTED_COLLEGES", []),
                ]
            ):
                r = client.post(
                    "/api/v1/tasks",
                    json={
                        "categoryId": CAT_TUTORING,
                        "title": f"Visibility Scope Task {idx} {scope}",
                        "description": "Testing multi-college discovery visibility scopes properly.",
                        "requiredSkills": ["python"],
                        "initialPricePaise": 20000 + idx * 1000,
                        "preferredStartAt": s,
                        "estimatedDurationMinutes": 45,
                        "completionDeadlineAt": d,
                        "serviceMode": "REMOTE",
                        "visibilityScope": scope,
                        "selectedCollegeIds": selected,
                        "categoryFields": {"subject": "Data Structures"},
                    },
                    headers=_auth_header(req["token"]),
                )
                assert r.status_code == 200, r.text
                tid = r.json()["id"]
                pub_res = client.post(f"/api/v1/tasks/{tid}/publish", headers=_auth_header(req["token"]))
                assert pub_res.status_code == 200
                created_ids.append(tid)

            same_id, sel_id, city_id, all_id = created_ids

            def feed_ids(token: str, query: str = "") -> list[str]:
                resp = client.get(
                    f"/api/v1/matching/feed?limit=10{query}",
                    headers=_auth_header(token),
                )
                assert resp.status_code == 200
                return [item["id"] for item in resp.json()["items"]]

            nit_ids = feed_ids(prov_nit["token"])
            assert {same_id, sel_id, city_id, all_id}.issubset(set(nit_ids))

            rsdc_ids = feed_ids(prov_rsdc["token"])  # Same city (New Delhi)
            assert same_id not in rsdc_ids
            assert sel_id not in rsdc_ids
            assert city_id in rsdc_ids and all_id in rsdc_ids

            ccsa_ids = feed_ids(prov_ccsa["token"])  # Bengaluru
            assert same_id not in ccsa_ids and city_id not in ccsa_ids
            assert sel_id in ccsa_ids and all_id in ccsa_ids

            # Cursor pagination test (limit=2 across 4 open tasks visible to prov_nit)
            page1 = client.get(
                "/api/v1/matching/feed?limit=2&sort=highest_price",
                headers=_auth_header(prov_nit["token"]),
            ).json()
            assert len(page1["items"]) == 2
            assert page1["totalEligible"] == 4
            assert page1["nextCursor"] is not None
            page2 = client.get(
                f"/api/v1/matching/feed?limit=2&sort=highest_price&cursor={page1['nextCursor']}",
                headers=_auth_header(prov_nit["token"]),
            ).json()
            assert len(page2["items"]) == 2
            assert page2["nextCursor"] is None
            combined = {x["id"] for x in page1["items"]} | {x["id"] for x in page2["items"]}
            assert combined == set(created_ids)

            # In-person task cannot invite REMOTE_ONLY provider
            inp = client.post(
                "/api/v1/tasks",
                json={
                    "categoryId": CAT_INPERSON_EVENT,
                    "title": "On-campus Event Logistics Assistant",
                    "description": "Coordinate equipment check-in at college auditorium.",
                    "requiredSkills": ["python"],
                    "initialPricePaise": 25000,
                    "preferredStartAt": s,
                    "estimatedDurationMinutes": 45,
                    "completionDeadlineAt": d,
                    "serviceMode": "ON_CAMPUS_SYNTHETIC",
                    "visibilityScope": "ALL_SUPPORTED_COLLEGES",
                },
                headers=_auth_header(req["token"]),
            )
            assert inp.status_code == 200
            inp_id = inp.json()["id"]
            client.post(f"/api/v1/tasks/{inp_id}/publish", headers=_auth_header(req["token"]))
            bad_inv = client.post(
                f"/api/v1/tasks/{inp_id}/invitations",
                json={"providerId": prov_ccsa["userId"]},
                headers=_auth_header(req["token"]),
            )
            assert bad_inv.status_code == 409

            # Block hides requester's tasks from blocker's feed
            blk = client.post(
                f"/api/v1/users/{req['userId']}/block",
                json={"reason": "Testing block filtering"},
                headers=_auth_header(prov_nit["token"]),
            )
            assert blk.status_code == 200
            assert feed_ids(prov_nit["token"]) == []

    def test_worker_expiry_review_deadline_disputes_and_admin_ops(self) -> None:
        setup_fresh_postgres()
        with TestClient(app) as client:
            admin_tok = _login_admin(client)
            req = _register_and_verify(
                client,
                email="exp.req@nit-demo.edu.example",
                name="Expiry Req",
                college_id=COLLEGE_NIT,
            )
            prov = _register_and_verify(
                client,
                email="exp.prov@nit-demo.edu.example",
                name="Expiry Prov",
                college_id=COLLEGE_NIT,
            )
            initial_balance = int(req["simulatedBalancePaise"])

            # 1. Reservation expires after requester commits -> full refund + task reopens
            s, d = _future_window(12, 6)
            t1 = client.post(
                "/api/v1/tasks",
                json={
                    "categoryId": CAT_TUTORING,
                    "title": "Expiry Reopen Verification Task",
                    "description": "Will be accepted, requester pays, reservation expires via worker.",
                    "requiredSkills": ["python"],
                    "initialPricePaise": 50000,
                    "preferredStartAt": s,
                    "estimatedDurationMinutes": 60,
                    "completionDeadlineAt": d,
                    "serviceMode": "REMOTE",
                    "visibilityScope": "SAME_COLLEGE",
                    "categoryFields": {"subject": "Operating Systems"},
                },
                headers=_auth_header(req["token"]),
            ).json()["id"]
            client.post(f"/api/v1/tasks/{t1}/publish", headers=_auth_header(req["token"]))
            o1 = client.post(
                f"/api/v1/tasks/{t1}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": f"acc1-{uuid.uuid4()}"},
                headers=_auth_header(prov["token"]),
            ).json()["orderId"]

            client.post(
                f"/api/v1/orders/{o1}/simulate-payment",
                json={"idempotencyKey": f"pay1-{uuid.uuid4()}", "acceptedTerms": True},
                headers=_auth_header(req["token"]),
            )

            with db.transaction() as conn:
                conn.execute(
                    "UPDATE orders SET reservation_expires_at = NOW() - INTERVAL '5 minutes' WHERE id = %s",
                    (o1,),
                )
            worker_stats = run_once()
            assert worker_stats["expiredOrders"] == 1
            assert worker_stats["reopenedTasks"] == 1

            bal = client.get("/api/v1/simulated-balance", headers=_auth_header(req["token"])).json()
            assert bal["availableBalancePaise"] == initial_balance

            late_dep = client.post(
                f"/api/v1/orders/{o1}/simulate-deposit",
                json={"idempotencyKey": f"dep-late-{uuid.uuid4()}", "acceptedTerms": True},
                headers=_auth_header(prov["token"]),
            )
            assert late_dep.status_code == 409

            # Reopened task can be accepted again cleanly
            reaccept = client.post(
                f"/api/v1/tasks/{t1}/accept",
                json={"expectedPriceVersion": 1, "idempotencyKey": f"acc2-{uuid.uuid4()}"},
                headers=_auth_header(prov["token"]),
            )
            assert reaccept.status_code == 200
            o2 = reaccept.json()["orderId"]

            client.post(
                f"/api/v1/orders/{o2}/simulate-payment",
                json={"idempotencyKey": f"pay2-{uuid.uuid4()}", "acceptedTerms": True},
                headers=_auth_header(req["token"]),
            )
            client.post(
                f"/api/v1/orders/{o2}/simulate-deposit",
                json={"idempotencyKey": f"dep2-{uuid.uuid4()}", "acceptedTerms": True},
                headers=_auth_header(prov["token"]),
            )
            client.post(f"/api/v1/orders/{o2}/start", headers=_auth_header(prov["token"]))
            client.post(
                f"/api/v1/orders/{o2}/complete",
                json={"completionNotes": "Completed work accurately on schedule."},
                headers=_auth_header(prov["token"]),
            )

            # Trigger review deadline -> notifies without penalizing provider
            with db.transaction() as conn:
                conn.execute(
                    "UPDATE orders SET completion_review_deadline_at = NOW() - INTERVAL '1 minute' WHERE id = %s",
                    (o2,),
                )
            review_run = client.post("/api/v1/admin/workers/run-expiry", headers=_auth_header(admin_tok))
            assert review_run.status_code == 200
            assert review_run.json()["reviewDeadlinesNotified"] == 1
            order_after = client.get(f"/api/v1/orders/{o2}", headers=_auth_header(prov["token"])).json()
            assert order_after["status"] == "COMPLETION_SUBMITTED"

            # Open dispute -> submit evidence -> admin resolves
            disp = client.post(
                f"/api/v1/orders/{o2}/disputes",
                json={"reason": "Deliverable missing section two", "evidenceSummary": "Check file log."},
                headers=_auth_header(req["token"]),
            )
            assert disp.status_code == 200, disp.text
            did = disp.json()["disputeId"]
            ev = client.post(
                f"/api/v1/disputes/{did}/evidence",
                json={"summary": "Uploaded updated walkthrough and benchmark screenshots."},
                headers=_auth_header(prov["token"]),
            )
            assert ev.status_code == 200

            res_disp = client.post(
                f"/api/v1/admin/disputes/{did}/resolve",
                json={
                    "outcome": "RESOLVED_PROVIDER_DEFAULT",
                    "resolutionReason": "Verified missing deliverable after review.",
                    "idempotencyKey": f"res-{uuid.uuid4()}",
                },
                headers=_auth_header(admin_tok),
            )
            assert res_disp.status_code == 200, res_disp.text
            assert res_disp.json()["status"] == "RESOLVED_PROVIDER_DEFAULT"

            # Admin colleges, categories, invitations, reports & global reconciliation
            inv_create = client.post(
                "/api/v1/admin/invitations",
                json={"code": "ADMIN-BATCH-01", "maxUses": 5, "expiresInHours": 24},
                headers=_auth_header(admin_tok),
            )
            assert inv_create.status_code == 200 and inv_create.json()["code"] == "ADMIN-BATCH-01"

            new_col = client.post(
                "/api/v1/admin/colleges",
                json={
                    "name": "Demo Institute of Design",
                    "shortName": "DID-Demo",
                    "city": "Pune",
                    "state": "Maharashtra",
                    "approvedDomains": ["did-demo.edu.example"],
                    "syntheticZones": [{"zoneCode": "PUNE-1", "label": "Kothrud", "lat": 18.5074, "lng": 73.8077}],
                },
                headers=_auth_header(admin_tok),
            )
            assert new_col.status_code == 200, new_col.text
            new_cat = client.post(
                "/api/v1/admin/categories",
                json={
                    "slug": "cad-review",
                    "name": "CAD Design Review",
                    "description": "Peer CAD review sessions.",
                    "supportsRemote": True,
                },
                headers=_auth_header(admin_tok),
            )
            assert new_cat.status_code == 200, new_cat.text

            rep = client.post(
                "/api/v1/reports",
                json={"targetType": "TASK", "targetId": t1, "reason": "Checking report submission and resolution."},
                headers=_auth_header(prov["token"]),
            )
            assert rep.status_code == 200
            rep_id = rep.json()["reportId"]
            rep_res = client.post(
                f"/api/v1/admin/reports/{rep_id}/resolve",
                json={"status": "REVIEWED", "adminNotes": "Reviewed and cleared."},
                headers=_auth_header(admin_tok),
            )
            assert rep_res.status_code == 200 and rep_res.json()["status"] == "REVIEWED"

            reconcile = client.get("/api/v1/admin/reconciliation", headers=_auth_header(admin_tok))
            assert reconcile.status_code == 200
            assert reconcile.json()["balanced"] is True
            assert reconcile.json()["unbalancedTransactionGroups"] == []
