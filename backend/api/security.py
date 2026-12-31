"""Pseudonymous session cookie management and HTTP 404 ownership guard."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, Request, Response, status

from backend.api.config import Settings


def get_or_create_session_id(
    request: Request,
    response: Response,
    settings: Settings,
) -> str:
    """Return the caller's session ID or issue a new HttpOnly SameSite=Strict cookie."""
    existing = request.cookies.get(settings.session_cookie_name)
    if existing:
        try:
            # Validate UUIDv4-like structure to prevent cookie injection.
            uuid.UUID(existing)
            return existing
        except ValueError:
            pass

    session_id = str(uuid.uuid4())
    response.set_cookie(
        key=settings.session_cookie_name,
        value=session_id,
        max_age=settings.session_max_age_seconds,
        httponly=True,
        samesite="strict",
        secure=False,  # localhost HTTP default; enable TLS in LAN proxy mode.
    )
    return session_id


def require_session_id(request: Request, settings: Settings) -> str:
    """Read session ID strictly without creating a new one."""
    session_id = request.cookies.get(settings.session_cookie_name)
    if not session_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resource not found.",
        )
    try:
        uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Resource not found.",
        ) from exc
    return session_id


def raise_not_found() -> None:
    """Uniform HTTP 404 response to prevent resource-existence enumeration (SDS §2.5.1)."""
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Resource not found.",
    )
