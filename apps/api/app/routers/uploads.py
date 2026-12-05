"""
Image uploads: profile avatars and task photos.

Clients send the raw image bytes as the request body (Content-Type: image/jpeg|png|webp),
which works identically from React Native (`fetch(uri).blob()`), browsers and curl and
avoids multipart parsing. The server validates magic bytes and size; the declared
Content-Type is never trusted.
"""
from __future__ import annotations

from typing import Any, Dict

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.core.security import get_current_user
from app.database import db
from app.routers.tasks import list_task_photos
from app.services.storage import delete_object, put_image, storage_path_from_url

router = APIRouter(prefix=settings.API_PREFIX, tags=["uploads"])


async def _read_capped_body(request: Request) -> bytes:
    chunks = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > settings.MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Image exceeds maximum size of {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.post("/users/me/avatar")
async def upload_avatar(request: Request, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    data = await _read_capped_body(request)
    stored = await run_in_threadpool(put_image, f"avatars/{user['id']}", data, base_url=_base_url(request))

    def _tx(conn: psycopg.Connection[Any]) -> str | None:
        prev = conn.execute("SELECT avatar_url FROM profiles WHERE id = %s FOR UPDATE", (user["id"],)).fetchone()
        conn.execute(
            "UPDATE profiles SET avatar_url = %s, updated_at = NOW() WHERE id = %s",
            (stored.public_url, user["id"]),
        )
        return prev["avatar_url"] if prev else None

    try:
        previous = await run_in_threadpool(db.run_in_transaction, _tx)
    except Exception:
        await run_in_threadpool(delete_object, stored.path)
        raise
    old_path = storage_path_from_url(previous)
    if old_path and old_path != stored.path:
        await run_in_threadpool(delete_object, old_path)
    return {"avatarUrl": stored.public_url}


@router.delete("/users/me/avatar")
def delete_avatar(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> str | None:
        prev = conn.execute("SELECT avatar_url FROM profiles WHERE id = %s FOR UPDATE", (user["id"],)).fetchone()
        conn.execute("UPDATE profiles SET avatar_url = NULL, updated_at = NOW() WHERE id = %s", (user["id"],))
        return prev["avatar_url"] if prev else None

    previous = db.run_in_transaction(_tx)
    old_path = storage_path_from_url(previous)
    if old_path:
        delete_object(old_path)
    return {"avatarUrl": None}


def _assert_task_owner_editable(conn: psycopg.Connection[Any], task_id: str, user_id: str) -> None:
    task = conn.execute("SELECT requester_id, status FROM tasks WHERE id = %s FOR UPDATE", (task_id,)).fetchone()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if str(task["requester_id"]) != user_id:
        raise HTTPException(status_code=403, detail="Only the requester can manage task photos")
    if task["status"] not in ("DRAFT", "OPEN"):
        raise HTTPException(status_code=409, detail="Photos can only be changed before the task is accepted")


@router.post("/tasks/{task_id}/photos")
async def upload_task_photo(
    task_id: str,
    request: Request,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    # Validate ownership & quota before accepting the bytes into storage.
    def _precheck(conn: psycopg.Connection[Any]) -> None:
        _assert_task_owner_editable(conn, task_id, user["id"])
        cnt = conn.execute("SELECT COUNT(*) AS c FROM task_attachments WHERE task_id = %s", (task_id,)).fetchone()
        if cnt and int(cnt["c"]) >= settings.MAX_TASK_PHOTOS:
            raise HTTPException(status_code=409, detail=f"A task can have at most {settings.MAX_TASK_PHOTOS} photos")

    await run_in_threadpool(db.run_in_transaction, _precheck)
    data = await _read_capped_body(request)
    stored = await run_in_threadpool(put_image, f"tasks/{task_id}", data, base_url=_base_url(request))

    def _tx(conn: psycopg.Connection[Any]) -> Dict[str, Any]:
        _assert_task_owner_editable(conn, task_id, user["id"])
        cnt = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(MAX(position), -1) AS maxpos FROM task_attachments WHERE task_id = %s",
            (task_id,),
        ).fetchone()
        assert cnt is not None
        if int(cnt["c"]) >= settings.MAX_TASK_PHOTOS:
            raise HTTPException(status_code=409, detail=f"A task can have at most {settings.MAX_TASK_PHOTOS} photos")
        conn.execute(
            """
            INSERT INTO task_attachments (task_id, uploader_id, storage_path, public_url, content_type, size_bytes, position)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (task_id, user["id"], stored.path, stored.public_url, stored.content_type, stored.size_bytes, int(cnt["maxpos"]) + 1),
        )
        conn.execute("UPDATE tasks SET updated_at = NOW() WHERE id = %s", (task_id,))
        return {"taskId": task_id, "photos": list_task_photos(conn, task_id)}

    try:
        return await run_in_threadpool(db.run_in_transaction, _tx)
    except Exception:
        await run_in_threadpool(delete_object, stored.path)
        raise


@router.delete("/tasks/{task_id}/photos/{photo_id}")
def delete_task_photo(task_id: str, photo_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    def _tx(conn: psycopg.Connection[Any]) -> tuple[str, Dict[str, Any]]:
        _assert_task_owner_editable(conn, task_id, user["id"])
        row = conn.execute(
            "DELETE FROM task_attachments WHERE id = %s AND task_id = %s RETURNING storage_path",
            (photo_id, task_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Photo not found")
        return row["storage_path"], {"taskId": task_id, "photos": list_task_photos(conn, task_id)}

    path, resp = db.run_in_transaction(_tx)
    delete_object(path)
    return resp
