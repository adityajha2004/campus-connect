"""
5-Stage Deterministic Bidirectional Matching Engine for PostgreSQL.
- Database-side indexed candidate retrieval & hard eligibility enforcement
- Zero N+1 queries (batch ARRAY skill/college fetch)
- Proportional weight redistribution for REMOTE services
- Neutral 0.5 defaults for missing optional features
- Stable cursor-based pagination & deterministic tie-breaking
- Synthetic discovery expansion within permitted scopes
"""
from __future__ import annotations

import base64
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psycopg
from fastapi import HTTPException

from app.config import settings
from app.core.security import haversine_km
from app.services.eligibility import ACTIVE_ORDER_STATUSES, assert_task_visible, parse_utc


def _encode_cursor(payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: Optional[str]) -> Optional[Dict[str, Any]]:
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        return dict(json.loads(base64.urlsafe_b64decode(padded)))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid pagination cursor: {exc}") from exc


def serialize_task_row(
    t: Dict[str, Any],
    *,
    required_skills: Optional[List[str]] = None,
    selected_college_ids: Optional[List[str]] = None,
    photos: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Public camelCase task projection shared by feeds, detail views and mutations."""
    return {
        "id": str(t["id"]),
        "requesterId": str(t["requester_id"]),
        "requesterName": t.get("requester_name"),
        "requesterAvatarUrl": t.get("requester_avatar_url"),
        "requesterRating": round(float(t["requester_rating"]), 2) if t.get("requester_rating") is not None else None,
        "requesterVerified": (t.get("requester_verification_status") == "VERIFIED")
        if t.get("requester_verification_status") is not None
        else None,
        "categoryId": str(t["category_id"]),
        "categoryName": t.get("category_name"),
        "categorySlug": t.get("category_slug"),
        "collegeId": str(t["college_id"]),
        "collegeName": t.get("college_name"),
        "title": t["title"],
        "description": t["description"],
        "initialPricePaise": int(t["initial_price_paise"]),
        "currentPricePaise": int(t["current_price_paise"]),
        "currency": t["currency"],
        "priceVersion": int(t["price_version"]),
        "preferredStartAt": t["preferred_start_at"].isoformat(),
        "estimatedDurationMinutes": int(t["estimated_duration_minutes"]),
        "completionDeadlineAt": t["completion_deadline_at"].isoformat(),
        "expiresAt": t["expires_at"].isoformat(),
        "serviceMode": t["service_mode"],
        "visibilityScope": t["visibility_scope"],
        "selectedCollegeIds": selected_college_ids if selected_college_ids is not None else [],
        "syntheticZoneCode": t.get("synthetic_zone_code"),
        "categoryFields": t.get("category_fields") or {},
        "status": t["status"],
        "requiredSkills": required_skills if required_skills is not None else [],
        "photos": photos if photos is not None else [],
        "coverPhotoUrl": t.get("cover_photo_url") or (photos[0]["url"] if photos else None),
        "createdAt": t["created_at"].isoformat(),
        "updatedAt": t["updated_at"].isoformat(),
    }


FEED_SORTS = ("recommended", "relevance", "newest", "highest_price", "lowest_price", "ending_soon", "starting_soon", "nearest")

# SQL ordering for sorts that do not depend on per-viewer scoring
_SQL_ORDER = {
    "newest": "t.created_at DESC, t.id DESC",
    "highest_price": "t.current_price_paise DESC, t.created_at DESC, t.id DESC",
    "lowest_price": "t.current_price_paise ASC, t.created_at DESC, t.id DESC",
    "ending_soon": "t.expires_at ASC, t.id ASC",
    "starting_soon": "t.preferred_start_at ASC, t.id ASC",
}

_CANDIDATE_CAP = 500


def _weighted(features: Dict[str, float], weights: Dict[str, float], skip: Optional[set[str]] = None) -> float:
    """Weighted mean with proportional redistribution of any skipped features' weight."""
    skip = skip or set()
    total_w = sum(w for k, w in weights.items() if k not in skip)
    if total_w <= 0:
        return 0.0
    return sum(weights[k] * features.get(k, 0.5) for k in weights if k not in skip) / total_w


def _page(results: List[Dict[str, Any]], cursor: Optional[str], limit: int, id_key: str) -> tuple[List[Dict[str, Any]], Optional[str]]:
    """Stable offset cursor with lastId verification (robust to rows disappearing between pages)."""
    data = _decode_cursor(cursor) or {}
    start_idx = 0
    offset = data.get("offset")
    last_id = data.get("lastId")
    if isinstance(offset, int) and 0 < offset <= len(results) and results[offset - 1][id_key] == last_id:
        start_idx = offset
    elif last_id:
        found = next((i for i, item in enumerate(results) if item[id_key] == last_id), None)
        if found is not None:
            start_idx = found + 1
        elif isinstance(offset, int):
            start_idx = min(max(offset, 0), len(results))
    page_items = results[start_idx : start_idx + limit]
    end_idx = start_idx + len(page_items)
    next_cursor = (
        _encode_cursor({"offset": end_idx, "lastId": page_items[-1][id_key]})
        if page_items and end_idx < len(results)
        else None
    )
    return page_items, next_cursor


def get_matching_feed(
    conn: psycopg.Connection[Any],
    user: Dict[str, Any],
    *,
    sort: str = "recommended",
    category_id: Optional[str] = None,
    category_ids: Optional[List[str]] = None,
    service_mode: Optional[str] = None,
    q: Optional[str] = None,
    min_price_paise: Optional[int] = None,
    max_price_paise: Optional[int] = None,
    college_id: Optional[str] = None,
    starts_within_hours: Optional[int] = None,
    expand_scope: bool = True,
    include_facets: bool = False,
    cursor: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    if sort not in FEED_SORTS:
        raise HTTPException(status_code=400, detail=f"Unsupported sort '{sort}'. Expected one of {list(FEED_SORTS)}")
    if min_price_paise is not None and max_price_paise is not None and min_price_paise > max_price_paise:
        raise HTTPException(status_code=400, detail="minPricePaise cannot exceed maxPricePaise")
    q_clean = (q or "").strip()[:120]
    if sort == "relevance" and not q_clean:
        sort = "recommended"

    uid = str(user["id"])
    user_college_id = str(user["college_id"])
    user_skills = {
        r["skill"] for r in conn.execute("SELECT skill FROM user_skills WHERE user_id = %s", (uid,)).fetchall()
    }
    pref = conn.execute("SELECT * FROM user_preferences WHERE user_id = %s", (uid,)).fetchone()
    pref_cats = {str(c) for c in (pref["preferred_category_ids"] or [])} if pref else set()
    min_pref_price = int(pref["min_preferred_price_paise"]) if pref else 2000

    u_col = conn.execute("SELECT city FROM colleges WHERE id = %s", (user_college_id,)).fetchone()
    user_city = u_col["city"] if u_col else ""

    # Hard eligibility & visibility pushed into indexed PostgreSQL query
    clauses = [
        "t.status = 'OPEN'",
        "t.expires_at > NOW()",
        "t.requester_id <> %s::uuid",
        "c.is_active = TRUE",
        """NOT EXISTS (
            SELECT 1 FROM blocked_users b
            WHERE (b.blocker_id = %s::uuid AND b.blocked_id = t.requester_id)
               OR (b.blocker_id = t.requester_id AND b.blocked_id = %s::uuid)
        )""",
        """(
            t.visibility_scope = 'ALL_SUPPORTED_COLLEGES'
            OR (t.visibility_scope = 'SAME_COLLEGE' AND t.college_id = %s::uuid)
            OR (t.visibility_scope = 'CITY_WIDE' AND col.city = %s)
            OR (t.visibility_scope = 'SELECTED_COLLEGES' AND (
                t.college_id = %s::uuid
                OR EXISTS (SELECT 1 FROM task_visibility tv WHERE tv.task_id = t.id AND tv.college_id = %s::uuid)
            ))
        )""",
    ]
    params: List[Any] = [uid, uid, uid, user_college_id, user_city, user_college_id, user_college_id]

    if user.get("availability_status") == "REMOTE_ONLY":
        clauses.append("t.service_mode = 'REMOTE'")
    elif service_mode:
        clauses.append("t.service_mode = %s")
        params.append(service_mode)

    cats = [c for c in (category_ids or []) if c]
    if category_id:
        cats.append(category_id)
    if cats:
        clauses.append("t.category_id = ANY(%s::uuid[])")
        params.append(list(dict.fromkeys(cats)))
    if college_id:
        clauses.append("t.college_id = %s::uuid")
        params.append(college_id)
    if min_price_paise is not None:
        clauses.append("t.current_price_paise >= %s")
        params.append(min_price_paise)
    if max_price_paise is not None:
        clauses.append("t.current_price_paise <= %s")
        params.append(max_price_paise)
    if starts_within_hours is not None:
        clauses.append("t.preferred_start_at <= NOW() + make_interval(hours => %s)")
        params.append(int(starts_within_hours))

    rank_select = "0.0::real AS search_rank"
    rank_params: List[Any] = []
    if q_clean:
        like = f"%{q_clean}%"
        clauses.append(
            """(
                t.search_vector @@ websearch_to_tsquery('simple', %s)
                OR t.title ILIKE %s
                OR t.description ILIKE %s
                OR c.name ILIKE %s
                OR EXISTS (SELECT 1 FROM task_required_skills trs WHERE trs.task_id = t.id AND trs.skill ILIKE %s)
            )"""
        )
        params.extend([q_clean, like, like, like, like])
        rank_select = (
            "(ts_rank(t.search_vector, websearch_to_tsquery('simple', %s))"
            " + CASE WHEN t.title ILIKE %s THEN 0.5 ELSE 0 END)::real AS search_rank"
        )
        rank_params = [q_clean, f"%{q_clean}%"]

    if not expand_scope:
        clauses.append("t.college_id = %s::uuid")
        params.append(user_college_id)

    # Filter out schedule overlaps for the viewing provider (when they have active orders)
    active_windows = conn.execute(
        """
        SELECT scheduled_start_at, scheduled_end_at
        FROM orders
        WHERE provider_id = %s::uuid AND status = ANY(%s)
        """,
        (uid, list(ACTIVE_ORDER_STATUSES)),
    ).fetchall()

    if sort in _SQL_ORDER:
        order_sql = _SQL_ORDER[sort]
    elif sort == "relevance":
        order_sql = "search_rank DESC, t.created_at DESC, t.id DESC"
    else:
        order_sql = "t.created_at DESC, t.id DESC"

    sql = f"""
        SELECT t.*, c.name AS category_name, c.slug AS category_slug,
               col.name AS college_name, col.city AS task_city,
               rp.display_name AS requester_name, rp.avatar_url AS requester_avatar_url,
               rp.verification_status AS requester_verification_status,
               NULLIF(rps.overall_avg_rating, 0) AS requester_rating,
               (SELECT ta.public_url FROM task_attachments ta
                 WHERE ta.task_id = t.id ORDER BY ta.position, ta.created_at LIMIT 1) AS cover_photo_url,
               {rank_select}
        FROM tasks t
        JOIN categories c ON c.id = t.category_id
        JOIN colleges col ON col.id = t.college_id
        JOIN profiles rp ON rp.id = t.requester_id
        LEFT JOIN provider_reputation_statistics rps ON rps.provider_id = t.requester_id
        WHERE {' AND '.join(clauses)}
        ORDER BY {order_sql}
        LIMIT {_CANDIDATE_CAP}
    """
    candidates = conn.execute(sql, [*rank_params, *params]).fetchall()
    cand_ids = [str(r["id"]) for r in candidates]

    skills_map: Dict[str, set[str]] = {tid: set() for tid in cand_ids}
    vis_map: Dict[str, List[str]] = {tid: [] for tid in cand_ids}
    if cand_ids:
        for row in conn.execute(
            "SELECT task_id, skill FROM task_required_skills WHERE task_id = ANY(%s::uuid[])",
            (cand_ids,),
        ).fetchall():
            skills_map[str(row["task_id"])].add(row["skill"])
        for row in conn.execute(
            "SELECT task_id, college_id FROM task_visibility WHERE task_id = ANY(%s::uuid[])",
            (cand_ids,),
        ).fetchall():
            vis_map[str(row["task_id"])].append(str(row["college_id"]))

    weights = settings.MATCH_REQUEST_WEIGHTS
    now_dt = datetime.now(timezone.utc)
    results: List[Dict[str, Any]] = []
    for t in candidates:
        tid = str(t["id"])
        t_start = parse_utc(t["preferred_start_at"])
        t_end = t_start + timedelta(minutes=int(t["estimated_duration_minutes"]))
        if any(w["scheduled_start_at"] < t_end and t_start < w["scheduled_end_at"] for w in active_windows):
            continue

        req_skills = skills_map.get(tid, set())
        avail = user.get("availability_status")
        features = {
            "category": 1.0 if (str(t["category_id"]) in pref_cats or not pref_cats) else 0.4,
            "skill": (len(user_skills & req_skills) / len(req_skills)) if req_skills else 0.5,
            "availability": 1.0
            if avail == "AVAILABLE"
            else (0.95 if avail == "REMOTE_ONLY" and t["service_mode"] == "REMOTE" else 0.35),
            "freshness": math.exp(-max(0.0, (now_dt - parse_utc(t["created_at"])).total_seconds() / 3600.0) / 24.0),
            "price": min(1.0, int(t["current_price_paise"]) / max(1, min_pref_price)) if min_pref_price else 0.5,
            "proximity": 0.5,
        }

        dist_km: Optional[float] = None
        if t["service_mode"] != "REMOTE" and user.get("synthetic_lat") is not None and t.get("synthetic_lat") is not None:
            dist_km = haversine_km(
                float(user["synthetic_lat"]),
                float(user["synthetic_lng"]),
                float(t["synthetic_lat"]),
                float(t["synthetic_lng"]),
            )
            features["proximity"] = math.exp(-dist_km / settings.PROXIMITY_SCALE_KM)

        score = _weighted(features, weights, skip={"proximity"} if t["service_mode"] == "REMOTE" else None)

        item = serialize_task_row(
            t,
            required_skills=sorted(req_skills),
            selected_college_ids=vis_map.get(tid, []),
        )
        item["matchScore"] = round(score, 6)
        item["searchRank"] = round(float(t["search_rank"] or 0.0), 6) if q_clean else None
        item["distanceKm"] = round(dist_km, 3) if dist_km is not None else None
        item["discoveryTier"] = "SAME_COLLEGE" if str(t["college_id"]) == user_college_id else t["visibility_scope"]
        results.append(item)

    if sort == "recommended":
        results.sort(key=lambda x: (x["matchScore"], x["createdAt"], x["id"]), reverse=True)
    elif sort == "nearest":
        results.sort(key=lambda x: (x["distanceKm"] if x["distanceKm"] is not None else 9999.0, -x["matchScore"], x["id"]))
    # SQL-ordered sorts (and relevance) are already in final order

    facets: Optional[Dict[str, Any]] = None
    if include_facets:
        by_cat: Dict[str, Dict[str, Any]] = {}
        for it in results:
            entry = by_cat.setdefault(it["categoryId"], {"categoryId": it["categoryId"], "categoryName": it["categoryName"], "count": 0})
            entry["count"] += 1
        prices = [it["currentPricePaise"] for it in results]
        facets = {
            "categories": sorted(by_cat.values(), key=lambda e: (-e["count"], e["categoryName"] or "")),
            "minPricePaise": min(prices) if prices else None,
            "maxPricePaise": max(prices) if prices else None,
        }

    page_items, next_cursor = _page(results, cursor, limit, "id")
    response: Dict[str, Any] = {
        "sort": sort,
        "query": q_clean or None,
        "items": page_items,
        "nextCursor": next_cursor,
        "totalEligible": len(results),
        "truncated": len(candidates) >= _CANDIDATE_CAP,
    }
    if facets is not None:
        response["facets"] = facets
    return response


def get_recommended_providers(
    conn: psycopg.Connection[Any],
    task_id: str,
    user: Dict[str, Any],
    *,
    sort: str = "recommended",
    cursor: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    task = conn.execute(
        """
        SELECT t.*, col.city AS task_city
        FROM tasks t
        JOIN colleges col ON col.id = t.college_id
        WHERE t.id = %s
        """,
        (task_id,),
    ).fetchone()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    assert_task_visible(conn, task, user)

    req_skills = {
        r["skill"]
        for r in conn.execute("SELECT skill FROM task_required_skills WHERE task_id = %s", (task_id,)).fetchall()
    }
    start_dt = parse_utc(task["preferred_start_at"])
    end_dt = start_dt + timedelta(minutes=int(task["estimated_duration_minutes"]))

    scope = task["visibility_scope"]
    avail_clause = "p.availability_status IN ('AVAILABLE', 'REMOTE_ONLY')" if task["service_mode"] == "REMOTE" else "p.availability_status = 'AVAILABLE'"

    scope_clause = "TRUE"
    scope_params: List[Any] = []
    if scope == "SAME_COLLEGE":
        scope_clause = "p.college_id = %s::uuid"
        scope_params.append(task["college_id"])
    elif scope == "CITY_WIDE":
        scope_clause = "col.city = %s"
        scope_params.append(task["task_city"])
    elif scope == "SELECTED_COLLEGES":
        scope_clause = """(
            p.college_id = %s::uuid
            OR EXISTS (SELECT 1 FROM task_visibility tv WHERE tv.task_id = %s::uuid AND tv.college_id = p.college_id)
        )"""
        scope_params.extend([task["college_id"], task_id])

    sql = f"""
        SELECT p.id, p.display_name, p.avatar_url, p.verification_status, p.college_id,
               col.name AS college_name, col.city AS college_city,
               p.availability_status, p.synthetic_zone_code, p.synthetic_lat, p.synthetic_lng,
               p.max_concurrent_commitments,
               COALESCE(pcs.avg_rating, 0.0) AS avg_rating,
               COALESCE(pcs.bayesian_rating, %s) AS bayesian_rating,
               COALESCE(pcs.review_count, 0) AS review_count,
               COALESCE(pcs.completed_order_count, 0) AS completed_count,
               COALESCE(pcs.completion_reliability, 0.8) AS completion_reliability,
               COALESCE(pcs.response_reliability, 0.8) AS response_reliability,
               (
                 SELECT COUNT(*) FROM orders ao
                 WHERE ao.provider_id = p.id AND ao.status = ANY(%s)
               ) AS active_commitments
        FROM profiles p
        JOIN colleges col ON col.id = p.college_id
        LEFT JOIN provider_category_statistics pcs
          ON pcs.provider_id = p.id AND pcs.category_id = %s::uuid
        WHERE p.id <> %s::uuid
          AND p.is_active = TRUE
          AND p.marketplace_restricted = FALSE
          AND p.verification_status = 'VERIFIED'
          AND p.role = 'STUDENT'
          AND {avail_clause}
          AND {scope_clause}
          AND NOT EXISTS (
              SELECT 1 FROM blocked_users b
              WHERE (b.blocker_id = %s::uuid AND b.blocked_id = p.id)
                 OR (b.blocker_id = p.id AND b.blocked_id = %s::uuid)
          )
          AND NOT EXISTS (
              SELECT 1 FROM orders o
              WHERE o.provider_id = p.id
                AND o.status = ANY(%s)
                AND o.scheduled_start_at < %s
                AND o.scheduled_end_at > %s
          )
          AND (
              NOT EXISTS (SELECT 1 FROM user_availability ua WHERE ua.user_id = p.id)
              OR EXISTS (
                  SELECT 1 FROM user_availability ua
                  WHERE ua.user_id = p.id AND ua.start_at <= %s AND ua.end_at >= %s
              )
          )
        ORDER BY COALESCE(pcs.bayesian_rating, %s) DESC, p.id ASC
        LIMIT 500
    """
    params: List[Any] = [
        settings.BAYESIAN_C,
        list(ACTIVE_ORDER_STATUSES),
        task["category_id"],
        task["requester_id"],
        *scope_params,
        task["requester_id"],
        task["requester_id"],
        list(ACTIVE_ORDER_STATUSES),
        end_dt,
        start_dt,
        start_dt,
        end_dt,
        settings.BAYESIAN_C,
    ]
    candidates = [
        r for r in conn.execute(sql, params).fetchall()
        if int(r["active_commitments"]) < int(r["max_concurrent_commitments"])
    ]
    cand_ids = [str(p["id"]) for p in candidates]

    skills_map: Dict[str, set[str]] = {pid: set() for pid in cand_ids}
    if cand_ids:
        for row in conn.execute(
            "SELECT user_id, skill FROM user_skills WHERE user_id = ANY(%s::uuid[])",
            (cand_ids,),
        ).fetchall():
            skills_map[str(row["user_id"])].add(row["skill"])

    scored: List[Dict[str, Any]] = []
    for p in candidates:
        pid = str(p["id"])
        p_skills = skills_map.get(pid, set())
        cat_rep_norm = max(0.0, min(1.0, float(p["bayesian_rating"]) / 5.0))
        skill_rel = (len(p_skills & req_skills) / len(req_skills)) if req_skills else 0.5
        avail_comp = (
            1.0
            if p["availability_status"] == "AVAILABLE"
            else (0.9 if p["availability_status"] == "REMOTE_ONLY" and task["service_mode"] == "REMOTE" else 0.4)
        )
        comp_rel = float(p["completion_reliability"])
        resp_rel = float(p["response_reliability"])

        dist_km: Optional[float] = None
        prox_band = "Remote Service"
        prox_score = 0.5
        if task["service_mode"] != "REMOTE" and p["synthetic_lat"] is not None and task["synthetic_lat"] is not None:
            dist_km = haversine_km(
                float(task["synthetic_lat"]),
                float(task["synthetic_lng"]),
                float(p["synthetic_lat"]),
                float(p["synthetic_lng"]),
            )
            prox_score = math.exp(-dist_km / settings.PROXIMITY_SCALE_KM)
            if p["synthetic_zone_code"] and p["synthetic_zone_code"] == task["synthetic_zone_code"]:
                prox_band = "Same Campus Zone (<350m)"
            elif str(p["college_id"]) == str(task["college_id"]):
                prox_band = "Same Campus (<1.5 km)"
            elif dist_km <= 5.0:
                prox_band = "Nearby College Zone (<5 km)"
            else:
                prox_band = "Cross-College"

        match_score = _weighted(
            {
                "reputation": cat_rep_norm,
                "proximity": prox_score,
                "availability": avail_comp,
                "skill": skill_rel,
                "reliability": comp_rel,
                "response": resp_rel,
            },
            settings.MATCH_PROVIDER_WEIGHTS,
            skip={"proximity"} if task["service_mode"] == "REMOTE" else None,
        )

        scored.append(
            {
                "providerId": pid,
                "displayName": p["display_name"],
                "avatarUrl": p["avatar_url"],
                "verificationStatus": p["verification_status"],
                "collegeId": str(p["college_id"]),
                "collegeName": p["college_name"],
                "categoryId": str(task["category_id"]),
                "categoryRating": round(float(p["avg_rating"]), 2),
                "bayesianRating": round(float(p["bayesian_rating"]), 4),
                "categoryReviewCount": int(p["review_count"]),
                "categoryCompletedCount": int(p["completed_count"]),
                "skills": sorted(p_skills),
                "availabilityStatus": p["availability_status"],
                "proximityBand": prox_band,
                "syntheticDistanceKm": round(dist_km, 3) if dist_km is not None else None,
                "completionReliability": round(comp_rel, 4),
                "matchScore": round(match_score, 6),
                "featureBreakdown": {
                    "categoryReputation": round(cat_rep_norm, 4),
                    "availabilityCompatibility": round(avail_comp, 4),
                    "skillRelevance": round(skill_rel, 4),
                    "completionReliability": round(comp_rel, 4),
                    "responseReliability": round(resp_rel, 4),
                    "proximityRelevance": 0.0 if task["service_mode"] == "REMOTE" else round(prox_score, 4),
                },
            }
        )

    if sort == "nearest":
        scored.sort(key=lambda x: (x["syntheticDistanceKm"] if x["syntheticDistanceKm"] is not None else 9999.0, -x["matchScore"], x["providerId"]))
    elif sort == "highest_rating":
        scored.sort(key=lambda x: (-x["bayesianRating"], -x["categoryCompletedCount"], x["providerId"]))
    elif sort == "most_reliable":
        scored.sort(key=lambda x: (-x["completionReliability"], -x["matchScore"], x["providerId"]))
    elif sort == "most_available":
        scored.sort(key=lambda x: (0 if x["availabilityStatus"] == "AVAILABLE" else 1, -x["matchScore"], x["providerId"]))
    else:
        scored.sort(key=lambda x: (-x["matchScore"], -x["bayesianRating"], x["providerId"]))

    page_items, next_cursor = _page(scored, cursor, limit, "providerId")
    return {
        "taskId": task_id,
        "sort": sort,
        "items": page_items,
        "nextCursor": next_cursor,
        "totalEligible": len(scored),
    }
