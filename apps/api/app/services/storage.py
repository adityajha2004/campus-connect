"""
Image storage for avatars and task photos.

Backends:
- local:    files written under LOCAL_UPLOAD_DIR and served by the API at /media/...
- supabase: Supabase Storage public bucket via the service-role REST API.

Uploads are validated by magic bytes (never by the client-declared content type)
and size-capped. File names are random UUIDs, so user input never reaches a path.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx
from fastapi import HTTPException

from app.config import settings

logger = logging.getLogger("campusconnect.storage")

ALLOWED_IMAGE_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


@dataclass
class StoredObject:
    path: str
    public_url: str
    content_type: str
    size_bytes: int


def sniff_image_type(data: bytes) -> Optional[str]:
    """Detect JPEG/PNG/WebP from file signatures."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image(data: bytes) -> str:
    if not data:
        raise HTTPException(status_code=400, detail="Empty upload")
    if len(data) > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Image exceeds maximum size of {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
    ctype = sniff_image_type(data)
    if not ctype:
        raise HTTPException(status_code=415, detail="Only JPEG, PNG or WebP images are supported")
    return ctype


def _local_root() -> Path:
    root = Path(settings.LOCAL_UPLOAD_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def local_media_root() -> Path:
    return _local_root()


def _public_local_url(path: str, base_url: Optional[str]) -> str:
    base = settings.PUBLIC_API_BASE_URL or (base_url or "").rstrip("/")
    return f"{base}/media/{path}"


def put_image(folder: str, data: bytes, *, base_url: Optional[str] = None) -> StoredObject:
    """Validate and persist an image under `folder/`. Returns its storage path and public URL."""
    ctype = validate_image(data)
    ext = ALLOWED_IMAGE_TYPES[ctype]
    safe_folder = "/".join(p for p in folder.split("/") if p and p not in (".", ".."))
    path = f"{safe_folder}/{uuid.uuid4().hex}.{ext}"

    if settings.STORAGE_BACKEND == "supabase":
        url = f"{settings.SUPABASE_URL}/storage/v1/object/{settings.STORAGE_BUCKET}/{path}"
        try:
            resp = httpx.post(
                url,
                content=data,
                headers={
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Content-Type": ctype,
                    "Cache-Control": "public, max-age=31536000, immutable",
                    "x-upsert": "false",
                },
                timeout=20.0,
            )
        except httpx.HTTPError as exc:
            logger.error("Supabase Storage upload failed: %s", exc)
            raise HTTPException(status_code=502, detail="Image storage is temporarily unavailable") from exc
        if resp.status_code >= 300:
            logger.error("Supabase Storage rejected upload: %s %s", resp.status_code, resp.text[:300])
            raise HTTPException(status_code=502, detail="Image storage rejected the upload")
        public_url = f"{settings.SUPABASE_URL}/storage/v1/object/public/{settings.STORAGE_BUCKET}/{path}"
        return StoredObject(path=path, public_url=public_url, content_type=ctype, size_bytes=len(data))

    target = _local_root() / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return StoredObject(path=path, public_url=_public_local_url(path, base_url), content_type=ctype, size_bytes=len(data))


def delete_object(path: str) -> None:
    """Best-effort delete; never raises (orphaned blobs are harmless and rare)."""
    if not path:
        return
    try:
        if settings.STORAGE_BACKEND == "supabase":
            httpx.request(
                "DELETE",
                f"{settings.SUPABASE_URL}/storage/v1/object/{settings.STORAGE_BUCKET}",
                json={"prefixes": [path]},
                headers={
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                },
                timeout=10.0,
            )
        else:
            target = (_local_root() / path).resolve()
            if _local_root().resolve() in target.parents and target.is_file():
                target.unlink()
    except Exception as exc:  # pragma: no cover - best effort
        logger.warning("Could not delete stored object %s: %s", path, exc)


def storage_path_from_url(url: Optional[str]) -> Optional[str]:
    """Recover the storage path from a public URL we issued (used to clean up replaced avatars)."""
    if not url:
        return None
    for marker in (f"/storage/v1/object/public/{settings.STORAGE_BUCKET}/", "/media/"):
        if marker in url:
            return url.split(marker, 1)[1]
    return None
