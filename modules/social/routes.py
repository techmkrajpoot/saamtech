from datetime import datetime, timedelta, timezone
import secrets
from typing import Any, Dict
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from modules.auth.jwt import get_current_user
from modules.common.config import (
    ALGORITHM,
    FACEBOOK_APP_ID,
    FACEBOOK_APP_SECRET,
    FACEBOOK_REDIRECT_URI,
)
from modules.common.database import get_db
from modules.common.logger import get_logger
from modules.common.models import SocialAccount

logger = get_logger(__name__)
router = APIRouter(prefix="/api/social", tags=["Social"])
FACEBOOK_API_VERSION = "v21.0"
FACEBOOK_OAUTH_STATE_PURPOSE = "facebook_oauth"
FACEBOOK_OAUTH_SCOPES = (
    "pages_show_list,pages_manage_posts,pages_read_engagement,"
    "pages_manage_ads,ads_management,leads_retrieval"
)


def _require_facebook_app_config() -> None:
    if not FACEBOOK_APP_ID or not FACEBOOK_APP_SECRET:
        raise HTTPException(
            status_code=503,
            detail="Facebook OAuth is not configured on the server.",
        )


def _create_facebook_oauth_state(org_id: str) -> str:
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    return jwt.encode(
        {
            "purpose": FACEBOOK_OAUTH_STATE_PURPOSE,
            "org_id": org_id,
            "nonce": secrets.token_urlsafe(24),
            "exp": expires_at,
        },
        FACEBOOK_APP_SECRET,
        algorithm=ALGORITHM,
    )


def _get_facebook_oauth_org_id(state: str) -> UUID:
    try:
        claims = jwt.decode(state, FACEBOOK_APP_SECRET, algorithms=[ALGORITHM])
        if claims.get("purpose") != FACEBOOK_OAUTH_STATE_PURPOSE or not claims.get("nonce"):
            raise HTTPException(status_code=400, detail="Invalid Facebook OAuth state.")
        return UUID(claims["org_id"])
    except (JWTError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired Facebook OAuth state.",
        ) from exc


async def _facebook_get(
    client: httpx.AsyncClient,
    path: str,
    params: Dict[str, str],
    operation: str,
) -> Dict[str, Any]:
    response = await client.get(
        f"https://graph.facebook.com/{FACEBOOK_API_VERSION}/{path}",
        params=params,
    )
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        logger.warning("Facebook OAuth %s failed with status %s", operation, response.status_code)
        raise HTTPException(
            status_code=502,
            detail=f"Facebook OAuth {operation} failed.",
        ) from exc

    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        logger.warning("Facebook OAuth %s returned an error response", operation)
        raise HTTPException(
            status_code=502,
            detail=f"Facebook OAuth {operation} failed.",
        )
    return payload


@router.get("/facebook/connect")
async def facebook_connect(current_user: dict = Depends(get_current_user)):
    _require_facebook_app_config()
    org_id = current_user.get("org_id")
    if not org_id:
        raise HTTPException(status_code=400, detail="An organization is required to connect Facebook.")

    params = {
        "client_id": FACEBOOK_APP_ID,
        "redirect_uri": FACEBOOK_REDIRECT_URI,
        "state": _create_facebook_oauth_state(str(org_id)),
        "scope": FACEBOOK_OAUTH_SCOPES,
        "response_type": "code",
    }
    return {
        "authorization_url": (
            f"https://www.facebook.com/{FACEBOOK_API_VERSION}/dialog/oauth?"
            f"{urlencode(params)}"
        )
    }


@router.get("/facebook/callback")
async def facebook_callback(
    code: str,
    state: str,
    db: AsyncSession = Depends(get_db),
):
    _require_facebook_app_config()
    org_id = _get_facebook_oauth_org_id(state)

    async with httpx.AsyncClient(timeout=20.0) as client:
        short_lived_token = await _facebook_get(
            client,
            "oauth/access_token",
            {
                "client_id": FACEBOOK_APP_ID,
                "client_secret": FACEBOOK_APP_SECRET,
                "redirect_uri": FACEBOOK_REDIRECT_URI,
                "code": code,
            },
            "authorization-code exchange",
        )
        short_token = short_lived_token.get("access_token")
        if not short_token:
            raise HTTPException(status_code=502, detail="Facebook did not return an access token.")

        long_lived_token = await _facebook_get(
            client,
            "oauth/access_token",
            {
                "grant_type": "fb_exchange_token",
                "client_id": FACEBOOK_APP_ID,
                "client_secret": FACEBOOK_APP_SECRET,
                "fb_exchange_token": short_token,
            },
            "long-lived token exchange",
        )
        user_token = long_lived_token.get("access_token")
        if not user_token:
            raise HTTPException(status_code=502, detail="Facebook did not return a long-lived access token.")

        pages = await _facebook_get(
            client,
            "me/accounts",
            {"fields": "id,name,access_token", "access_token": user_token},
            "Page lookup",
        )

    connected_pages = []
    for page in pages.get("data", []):
        page_id = page.get("id")
        page_token = page.get("access_token")
        if not page_id or not page_token:
            continue

        result = await db.execute(
            select(SocialAccount).where(
                SocialAccount.organization_id == org_id,
                SocialAccount.platform == "facebook",
                SocialAccount.account_id == page_id,
            ).limit(1)
        )
        account = result.scalar_one_or_none()
        if account:
            account.access_token = page_token
            account.is_active = True
            account.settings = {**(account.settings or {}), "name": page.get("name")}
        else:
            db.add(
                SocialAccount(
                    organization_id=org_id,
                    platform="facebook",
                    account_id=page_id,
                    access_token=page_token,
                    is_active=True,
                    settings={"name": page.get("name")},
                )
            )
        connected_pages.append({"id": page_id, "name": page.get("name")})

    if not connected_pages:
        raise HTTPException(
            status_code=400,
            detail="No Facebook Pages with access tokens were returned. Check the granted Page permissions.",
        )

    await db.commit()
    return {"status": "connected", "pages": connected_pages}


@router.post("/webhook/facebook-leads")
async def facebook_lead_webhook(request: Request):
    """Endpoint for Facebook to send lead data."""
    data = await request.json()
    logger.info(f"Received Facebook lead: {data}")
    # Process lead data (store in your database)
    return {"status": "ok"}