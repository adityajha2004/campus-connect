"""Availability status, explicit availability windows, concurrency cap, and ephemeral presence."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import psycopg
from fastapi import HTTPException

from app.config import settings

VALID_AVAILABILITY_STATUSES = ("AVAILABLE", "BUSY", "UNAVAILABLE", "REMOTE_ONLY")


def intervals_overlap(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    return start_a < end_b and start_b < end_a


def get_availability_summary(conn: psycopg.Connection[Any], user_id: str) -> Dict[str, Any]:
    prof = conn.execute(
        "SELECT availability_status, max_concurrent_commitments FROM profiles WHERE id = %s",
        (user_id,),
    ).fetchone()
    windows = conn.execute(
        "SELECT id, start_at, end_at, is_recurring FROM user_availability WHERE user_id = %s ORDER BY start_at ASC",
        (user_id,),
    ).fetchall()
    pres = conn.execute(
        "SELECT is_opt_in, last_seen_at, expires_at FROM user_presence WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    now = datetime.now(timezone.utc)
    presence_active = bool(pres and pres["is_opt_in"] and pres["expires_at"] > now)
    return {
        "availabilityStatus": prof["availability_status"] if prof else "UNAVAILABLE",
        "maxConcurrentCommitments": int(prof["max_concurrent_commitments"]) if prof else 2,
        "windows": [
            {
                "id": str(w["id"]),
                "startAt": w["start_at"].isoformat(),
                "endAt": w["end_at"].isoformat(),
                "isRecurring": bool(w["is_recurring"]),
            }
            for w in windows
        ],
        "presence": {
            "isOptIn": bool(pres["is_opt_in"]) if pres else False,
            "isOnline": presence_active,
            "lastSeenAt": pres["last_seen_at"].isoformat() if pres else None,
            "expiresAt": pres["expires_at"].isoformat() if pres else None,
        },
    }


def update_user_availability(
    conn: psycopg.Connection[Any],
    user_id: str,
    *,
    availability_status: str | None = None,
    max_concurrent_commitments: int | None = None,
    windows: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    if availability_status is not None:
        if availability_status not in VALID_AVAILABILITY_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid availabilityStatus")
        conn.execute(
            "UPDATE profiles SET availability_status = %s, updated_at = NOW() WHERE id = %s",
            (availability_status, user_id),
        )

    if max_concurrent_commitments is not None:
        if not (1 <= max_concurrent_commitments <= 10):
            raise HTTPException(status_code=400, detail="maxConcurrentCommitments must be between 1 and 10")
        conn.execute(
            "UPDATE profiles SET max_concurrent_commitments = %s, updated_at = NOW() WHERE id = %s",
            (max_concurrent_commitments, user_id),
        )

    if windows is not None:
        if len(windows) > 50:
            raise HTTPException(status_code=400, detail="At most 50 availability windows are allowed")
        parsed_windows: List[tuple[datetime, datetime, bool]] = []
        for w in windows:
            try:
                s_dt = datetime.fromisoformat(str(w["startAt"]).replace("Z", "+00:00"))
                e_dt = datetime.fromisoformat(str(w["endAt"]).replace("Z", "+00:00"))
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Invalid availability window timestamp: {exc}") from exc
            if e_dt <= s_dt:
                raise HTTPException(status_code=400, detail="Availability window endAt must be strictly after startAt")
            parsed_windows.append((s_dt, e_dt, bool(w.get("isRecurring", False))))

        conn.execute("DELETE FROM user_availability WHERE user_id = %s", (user_id,))
        for s_dt, e_dt, rec in parsed_windows:
            conn.execute(
                "INSERT INTO user_availability (user_id, start_at, end_at, is_recurring) VALUES (%s, %s, %s, %s)",
                (user_id, s_dt, e_dt, rec),
            )

    return get_availability_summary(conn, user_id)


def update_ephemeral_presence(
    conn: psycopg.Connection[Any],
    user_id: str,
    *,
    is_opt_in: bool,
) -> Dict[str, Any]:
    exp = datetime.now(timezone.utc) + timedelta(seconds=settings.PRESENCE_EXPIRATION_SEC)
    conn.execute(
        """
        INSERT INTO user_presence (user_id, is_opt_in, last_seen_at, expires_at)
        VALUES (%s, %s, NOW(), %s)
        ON CONFLICT (user_id) DO UPDATE SET
          is_opt_in = EXCLUDED.is_opt_in,
          last_seen_at = NOW(),
          expires_at = EXCLUDED.expires_at
        """,
        (user_id, is_opt_in, exp),
    )
    return {
        "isOptIn": is_opt_in,
        "isOnline": is_opt_in,
        "expiresAt": exp.isoformat(),
    }
