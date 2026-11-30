"""
Category-specific Bayesian reputation and smoothed completion reliability service.
Unresolved disputes and no-fault cancellations are excluded from default statistics.
"""
from __future__ import annotations

from typing import Any

import psycopg

from app.config import settings


def compute_bayesian_rating(review_count: int, avg_rating: float) -> float:
    if review_count <= 0:
        return settings.BAYESIAN_C
    return (review_count * avg_rating + settings.BAYESIAN_M * settings.BAYESIAN_C) / (
        review_count + settings.BAYESIAN_M
    )


def compute_completion_reliability(successful_orders: int, confirmed_defaults: int) -> float:
    return (successful_orders + settings.RELIABILITY_ALPHA) / (
        successful_orders + confirmed_defaults + settings.RELIABILITY_ALPHA + settings.RELIABILITY_BETA
    )


def update_reputation_stats(conn: psycopg.Connection[Any], provider_id: str, category_id: str) -> None:
    """Transactionally recompute and persist category-specific and overall provider reputation stats."""
    rev_row = conn.execute(
        """
        SELECT COUNT(*) AS cnt, COALESCE(AVG(rating), 0)::double precision AS avg_r
        FROM reviews
        WHERE reviewed_user_id = %s AND category_id = %s AND moderation_status = 'PUBLISHED'
        """,
        (provider_id, category_id),
    ).fetchone()
    v = int(rev_row["cnt"]) if rev_row else 0
    r = float(rev_row["avg_r"]) if rev_row else 0.0
    bayesian = compute_bayesian_rating(v, r)

    counts = conn.execute(
        """
        SELECT
          COUNT(*) FILTER (WHERE o.status = 'SETTLED' AND s.outcome = 'SUCCESSFUL_COMPLETION') AS comp_cnt,
          COUNT(*) FILTER (WHERE s.outcome = 'PROVIDER_DEFAULT') AS def_cnt,
          MAX(o.settled_at) FILTER (WHERE o.status = 'SETTLED' AND s.outcome = 'SUCCESSFUL_COMPLETION') AS last_svc
        FROM orders o
        LEFT JOIN settlements s ON s.order_id = o.id
        WHERE o.provider_id = %s AND o.category_id = %s
        """,
        (provider_id, category_id),
    ).fetchone()
    comp_cnt = int(counts["comp_cnt"]) if counts else 0
    def_cnt = int(counts["def_cnt"]) if counts else 0
    last_svc = counts["last_svc"] if counts else None

    disp_row = conn.execute(
        """
        SELECT COUNT(*) AS c
        FROM disputes d
        JOIN orders o ON o.id = d.order_id
        WHERE o.provider_id = %s AND o.category_id = %s
        """,
        (provider_id, category_id),
    ).fetchone()
    disp_cnt = int(disp_row["c"]) if disp_row else 0
    reliability = compute_completion_reliability(comp_cnt, def_cnt)

    conn.execute(
        """
        INSERT INTO provider_category_statistics
          (provider_id, category_id, avg_rating, bayesian_rating, review_count,
           completed_order_count, confirmed_default_count, dispute_count,
           completion_reliability, last_service_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        ON CONFLICT (provider_id, category_id) DO UPDATE SET
          avg_rating = EXCLUDED.avg_rating,
          bayesian_rating = EXCLUDED.bayesian_rating,
          review_count = EXCLUDED.review_count,
          completed_order_count = EXCLUDED.completed_order_count,
          confirmed_default_count = EXCLUDED.confirmed_default_count,
          dispute_count = EXCLUDED.dispute_count,
          completion_reliability = EXCLUDED.completion_reliability,
          last_service_at = COALESCE(EXCLUDED.last_service_at, provider_category_statistics.last_service_at),
          updated_at = NOW()
        """,
        (
            provider_id,
            category_id,
            round(r, 4),
            round(bayesian, 4),
            v,
            comp_cnt,
            def_cnt,
            disp_cnt,
            round(reliability, 4),
            last_svc,
        ),
    )

    ov_rev = conn.execute(
        """
        SELECT COUNT(*) AS cnt, COALESCE(AVG(rating), 0)::double precision AS avg_r
        FROM reviews
        WHERE reviewed_user_id = %s AND moderation_status = 'PUBLISHED'
        """,
        (provider_id,),
    ).fetchone()
    ov_orders = conn.execute(
        """
        SELECT
          COUNT(*) FILTER (WHERE o.status = 'SETTLED' AND s.outcome = 'SUCCESSFUL_COMPLETION') AS comp_cnt,
          COUNT(*) FILTER (WHERE s.outcome = 'PROVIDER_DEFAULT') AS def_cnt
        FROM orders o
        LEFT JOIN settlements s ON s.order_id = o.id
        WHERE o.provider_id = %s
        """,
        (provider_id,),
    ).fetchone()
    tot_comp = int(ov_orders["comp_cnt"]) if ov_orders else 0
    tot_def = int(ov_orders["def_cnt"]) if ov_orders else 0
    ov_rel = compute_completion_reliability(tot_comp, tot_def)
    conn.execute(
        """
        INSERT INTO provider_reputation_statistics
          (provider_id, overall_avg_rating, overall_review_count, total_completed_orders,
           total_confirmed_defaults, overall_reliability, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, NOW())
        ON CONFLICT (provider_id) DO UPDATE SET
          overall_avg_rating = EXCLUDED.overall_avg_rating,
          overall_review_count = EXCLUDED.overall_review_count,
          total_completed_orders = EXCLUDED.total_completed_orders,
          total_confirmed_defaults = EXCLUDED.total_confirmed_defaults,
          overall_reliability = EXCLUDED.overall_reliability,
          updated_at = NOW()
        """,
        (
            provider_id,
            round(float(ov_rev["avg_r"]) if ov_rev else 0.0, 4),
            int(ov_rev["cnt"]) if ov_rev else 0,
            tot_comp,
            tot_def,
            round(ov_rel, 4),
        ),
    )


def rebuild_all_reputation_stats(conn: psycopg.Connection[Any]) -> int:
    pairs = conn.execute(
        """
        SELECT DISTINCT provider_id, category_id FROM orders
        UNION
        SELECT DISTINCT reviewed_user_id AS provider_id, category_id FROM reviews
        """
    ).fetchall()
    for row in pairs:
        update_reputation_stats(conn, str(row["provider_id"]), str(row["category_id"]))
    return len(pairs)
