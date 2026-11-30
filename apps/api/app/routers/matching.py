"""Bidirectional 5-Stage Deterministic Matching Feed & Provider Recommendation Endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query

from app.core.security import get_current_user
from app.database import db
from app.services.matching import get_matching_feed, get_recommended_providers

router = APIRouter(prefix="/api/v1/matching", tags=["matching"])


@router.get("/feed")
def matching_feed(
    sort: str = Query("recommended"),
    categoryId: Optional[str] = None,
    serviceMode: Optional[str] = None,
    q: Optional[str] = None,
    minPricePaise: Optional[int] = Query(default=None, ge=0),
    maxPricePaise: Optional[int] = Query(default=None, ge=0),
    collegeId: Optional[str] = None,
    expandScope: bool = Query(True),
    cursor: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        res = get_matching_feed(
            conn,
            user,
            sort=sort,
            category_id=categoryId,
            service_mode=serviceMode,
            q=q,
            min_price_paise=minPricePaise,
            max_price_paise=maxPricePaise,
            college_id=collegeId,
            expand_scope=expandScope,
            cursor=cursor,
            limit=limit,
        )
        conn.commit()
        return res


@router.get("/tasks/{task_id}/providers")
def recommended_providers(
    task_id: str,
    sort: str = Query("recommended"),
    cursor: Optional[str] = None,
    limit: int = Query(20, ge=1, le=100),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    with db.get_conn() as conn:
        res = get_recommended_providers(
            conn,
            task_id,
            user,
            sort=sort,
            cursor=cursor,
            limit=limit,
        )
        conn.commit()
        return res
