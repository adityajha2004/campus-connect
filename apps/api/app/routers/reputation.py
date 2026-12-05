"""Category-specific reviews and Bayesian reputation lookup endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app.config import settings
from app.core.security import get_current_user
from app.database import db
from app.services.events import emit_notification
from app.services.reputation import update_reputation_stats

router = APIRouter(prefix=settings.API_PREFIX, tags=["reputation"])


class ReviewReq(BaseModel):
    orderId: str
    rating: int = Field(ge=1, le=5)
    comment: Optional[str] = Field(default=None, max_length=1000)


@router.post("/reviews")
def create_review(req: ReviewReq, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        o = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (req.orderId,)).fetchone()
        if not o:
            raise HTTPException(status_code=404, detail="Order not found")
        if str(o["requester_id"]) != user["id"]:
            raise HTTPException(status_code=403, detail="Only the order requester can review the provider")
        if str(o["provider_id"]) == user["id"]:
            raise HTTPException(status_code=403, detail="Cannot review yourself")
        if o["status"] != "SETTLED":
            raise HTTPException(status_code=409, detail="Reviews are allowed only on settled orders")

        try:
            rev = conn.execute(
                """
                INSERT INTO reviews
                  (order_id, reviewer_id, reviewed_user_id, category_id, rating, comment, moderation_status)
                VALUES (%s, %s, %s, %s, %s, %s, 'PUBLISHED')
                RETURNING id, created_at
                """,
                (o["id"], user["id"], o["provider_id"], o["category_id"], req.rating, req.comment),
            ).fetchone()
        except UniqueViolation as exc:
            raise HTTPException(status_code=409, detail="Duplicate review for this order") from exc

        assert rev is not None
        rid = str(rev["id"])
        update_reputation_stats(conn, str(o["provider_id"]), str(o["category_id"]))
        emit_notification(
            conn,
            str(o["provider_id"]),
            "REVIEW_RECEIVED",
            "New Review Received",
            f"You received a {req.rating}-star review!",
            {"orderId": str(o["id"]), "rating": req.rating},
            dedupe_key=f"rev-{rid}",
        )
        return {
            "reviewId": rid,
            "orderId": str(o["id"]),
            "categoryId": str(o["category_id"]),
            "rating": req.rating,
        }

    return db.run_in_transaction(_tx)


@router.get("/users/{target_id}/reputation")
def get_user_reputation(target_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    with db.get_conn() as conn:
        overall = conn.execute(
            "SELECT * FROM provider_reputation_statistics WHERE provider_id = %s",
            (target_id,),
        ).fetchone()
        cats = conn.execute(
            """
            SELECT pcs.*, c.name AS category_name, c.slug AS category_slug
            FROM provider_category_statistics pcs
            JOIN categories c ON c.id = pcs.category_id
            WHERE pcs.provider_id = %s
            ORDER BY pcs.completed_order_count DESC, pcs.bayesian_rating DESC
            """,
            (target_id,),
        ).fetchall()
        reviews = conn.execute(
            """
            SELECT r.id, r.order_id, r.category_id, c.name AS category_name,
                   r.rating, r.comment, r.created_at, p.display_name AS reviewer_name
            FROM reviews r
            JOIN categories c ON c.id = r.category_id
            JOIN profiles p ON p.id = r.reviewer_id
            WHERE r.reviewed_user_id = %s AND r.moderation_status = 'PUBLISHED'
            ORDER BY r.created_at DESC
            LIMIT 25
            """,
            (target_id,),
        ).fetchall()
        conn.commit()
        return {
            "overall": (
                {
                    "providerId": str(overall["provider_id"]),
                    "overallAvgRating": float(overall["overall_avg_rating"]),
                    "overallReviewCount": int(overall["overall_review_count"]),
                    "totalCompletedOrders": int(overall["total_completed_orders"]),
                    "totalConfirmedDefaults": int(overall["total_confirmed_defaults"]),
                    "overallReliability": float(overall["overall_reliability"]),
                }
                if overall
                else None
            ),
            "categories": [
                {
                    "categoryId": str(r["category_id"]),
                    "categoryName": r["category_name"],
                    "categorySlug": r["category_slug"],
                    "avgRating": float(r["avg_rating"]),
                    "avg_rating": float(r["avg_rating"]),
                    "bayesianRating": float(r["bayesian_rating"]),
                    "reviewCount": int(r["review_count"]),
                    "completedOrderCount": int(r["completed_order_count"]),
                    "confirmedDefaultCount": int(r["confirmed_default_count"]),
                    "disputeCount": int(r["dispute_count"]),
                    "completionReliability": float(r["completion_reliability"]),
                    "responseReliability": float(r["response_reliability"]),
                }
                for r in cats
            ],
            "reviews": [
                {
                    "id": str(rv["id"]),
                    "orderId": str(rv["order_id"]),
                    "categoryId": str(rv["category_id"]),
                    "categoryName": rv["category_name"],
                    "rating": int(rv["rating"]),
                    "comment": rv["comment"],
                    "reviewerName": rv["reviewer_name"],
                    "createdAt": rv["created_at"].isoformat(),
                }
                for rv in reviews
            ],
        }
