"""Connect and manage Instagram professional accounts through Instagram Login."""
from datetime import datetime, timedelta, timezone
import secrets

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, HttpUrl, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.routes.auth import get_current_user
from src.config.settings import SETTINGS
from src.core.logging_config import get_logger
from src.database.connection import get_db_session
from src.database.models import ContentStatus, ContentType, GeneratedContent, InstagramAccount, PublishedPost, User
from src.instagram.auth_flow import InstagramAuthFlow
from src.instagram.graph_api_client import InstagramGraphAPI
from src.auth.auth_service import decrypt_token

logger = get_logger("api.routes.accounts")
router = APIRouter()


class PublishImageRequest(BaseModel):
    image_url: HttpUrl
    caption: str = Field(max_length=2200)
    alt_text: str | None = Field(default=None, max_length=1000)

    @field_validator("image_url")
    @classmethod
    def require_https(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https":
            raise ValueError("Instagram must be able to fetch the image over HTTPS")
        return value


def _oauth_flow() -> InstagramAuthFlow:
    return InstagramAuthFlow(redirect_uri=SETTINGS.META_REDIRECT_URI)


@router.post("/connect-url")
async def get_connect_url(user: User = Depends(get_current_user)):
    """Create a short lived, signed OAuth state and the official Instagram Login URL."""
    if not SETTINGS.META_APP_ID or not SETTINGS.META_APP_SECRET:
        raise HTTPException(status_code=503, detail="Instagram Login is not configured")
    if not SETTINGS.JWT_SECRET:
        raise HTTPException(status_code=503, detail="Server authentication is not configured")
    state = jwt.encode({
        "sub": str(user.id), "purpose": "instagram_oauth", "nonce": secrets.token_urlsafe(24),
        "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }, SETTINGS.JWT_SECRET, algorithm=SETTINGS.JWT_ALGORITHM)
    return {"authorization_url": _oauth_flow().get_authorization_url(state=state, redirect_uri=SETTINGS.META_REDIRECT_URI)}


@router.get("/callback")
async def handle_callback(
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
    session: AsyncSession = Depends(get_db_session),
):
    """Exchange the one-time authorization code and bind the account to its owner."""
    try:
        claims = jwt.decode(state, SETTINGS.JWT_SECRET, algorithms=[SETTINGS.JWT_ALGORITHM])
    except (jwt.InvalidTokenError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")
    if claims.get("purpose") != "instagram_oauth":
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    try:
        user_id = int(claims["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    user_result = await session.execute(select(User).where(User.id == user_id))
    user = user_result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=400, detail="The user who started this connection is no longer active")

    try:
        result = await _oauth_flow().full_auth_flow(code, redirect_uri=SETTINGS.META_REDIRECT_URI)
    except Exception:
        logger.exception("Instagram OAuth code exchange failed")
        raise HTTPException(status_code=502, detail="Instagram authorization failed")

    profile = result["profile"]
    account_id = str(result["user_id"])
    existing = await session.execute(select(InstagramAccount).where(InstagramAccount.ig_user_id == account_id))
    account = existing.scalar_one_or_none()
    if account and account.user_id != user.id:
        raise HTTPException(status_code=409, detail="This Instagram account is already connected to another user")
    expires = result.get("expires_in") or 5_184_000
    expiry = datetime.now(timezone.utc) + timedelta(seconds=int(expires))
    if account is None:
        account = InstagramAccount(
            user_id=user.id, ig_user_id=account_id, facebook_page_id=None,
            encrypted_access_token=result["encrypted_token"], token_expires_at=expiry,
            account_name=profile.get("name") or profile.get("username") or account_id,
            account_username=profile.get("username"),
        )
        session.add(account)
    else:
        account.encrypted_access_token = result["encrypted_token"]
        account.token_expires_at = expiry
        account.account_name = profile.get("name") or profile.get("username") or account.account_name
        account.account_username = profile.get("username")
        account.is_active = True
    await session.commit()
    return RedirectResponse(url="/#accounts", status_code=303)


@router.get("")
async def list_accounts(user: User = Depends(get_current_user), session: AsyncSession = Depends(get_db_session)):
    rows = await session.execute(select(InstagramAccount).where(InstagramAccount.user_id == user.id, InstagramAccount.is_active.is_(True)))
    return {"accounts": [{"id": a.id, "ig_user_id": a.ig_user_id, "username": a.account_username, "name": a.account_name, "token_expires_at": a.token_expires_at.isoformat() if a.token_expires_at else None} for a in rows.scalars().all()]}


@router.post("/{account_id}/publish-image")
async def publish_image(
    account_id: int,
    request: PublishImageRequest,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Publish an HTTPS image through Meta's official Instagram content publishing API."""
    row = await session.execute(select(InstagramAccount).where(
        InstagramAccount.id == account_id,
        InstagramAccount.user_id == user.id,
        InstagramAccount.is_active.is_(True),
    ))
    account = row.scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=404, detail="Instagram account not found")
    try:
        async with InstagramGraphAPI(decrypt_token(account.encrypted_access_token), account.ig_user_id) as api:
            container_id = await api.create_image_container(str(request.image_url), request.caption, alt_text=request.alt_text)
            await api.wait_for_container(container_id)
            media_id = await api.publish_container(container_id)
    except Exception:
        logger.exception("Instagram publishing failed for account id=%s", account.id)
        raise HTTPException(status_code=502, detail="Instagram could not publish this image")

    content = GeneratedContent(
        instagram_account_id=account.id,
        caption=request.caption,
        alt_text=request.alt_text,
        content_type=ContentType.IMAGE,
        image_urls=[str(request.image_url)],
        status=ContentStatus.PUBLISHED,
    )
    session.add(content)
    await session.flush()
    post = PublishedPost(
        instagram_account_id=account.id,
        generated_content_id=content.id,
        ig_media_id=media_id,
        ig_container_id=container_id,
    )
    session.add(post)
    await session.commit()
    return {"status": "published", "media_id": media_id}


@router.delete("/{account_id}")
async def disconnect_account(account_id: int, user: User = Depends(get_current_user), session: AsyncSession = Depends(get_db_session)):
    rows = await session.execute(select(InstagramAccount).where(InstagramAccount.id == account_id, InstagramAccount.user_id == user.id))
    account = rows.scalar_one_or_none()
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    account.is_active = False
    account.encrypted_access_token = ""
    await session.commit()
    return {"message": "Instagram account disconnected"}
