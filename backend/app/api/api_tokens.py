"""API tokens: create, list and revoke your own; admins see anyone's (C-030).

Every handler refuses a request that was itself authenticated by a token
(403 ``token_cannot_manage_tokens``), so a leaked token cannot mint a
longer-lived one or hide itself. The plaintext is returned once, by the
create call, and is written to no column, log line or audit row.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.logger import log_action
from app.auth.api_tokens import TOKEN_CANNOT_MANAGE_TOKENS, generate_token, token_in_use
from app.auth.permissions import ANYWHERE, BoundScope, known_permissions, permissions_for, require
from app.db import get_db
from app.models.api_token import ApiToken
from app.models.user import User

router = APIRouter(tags=["api-tokens"])

#: Longest lifetime a client may ask for. "Never" is ``expires_in_days`` null.
MAX_EXPIRY_DAYS = 3650


class ApiTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    #: Days until the token stops working; null for a token that does not
    #: expire.
    expires_in_days: int | None = Field(default=None, ge=1, le=MAX_EXPIRY_DAYS)
    #: The permissions the token is limited to; null for everything its
    #: owner holds, now and later.
    permissions: list[str] | None = None


class ApiTokenRead(BaseModel):
    id: int
    user_id: int
    name: str
    token_prefix: str
    permissions: list[str] | None
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class ApiTokenCreated(ApiTokenRead):
    #: The token itself. Shown once; only its hash is kept.
    token: str


def _refuse_token(user: User) -> None:
    if token_in_use(user) is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=TOKEN_CANNOT_MANAGE_TOKENS)


def _audit_state(row: ApiToken) -> dict:
    return {
        "user_id": row.user_id,
        "name": row.name,
        "token_prefix": row.token_prefix,
        "permissions": row.permissions,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


async def _revoke(db: AsyncSession, row: ApiToken, actor: User) -> ApiToken:
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        await log_action(
            db=db,
            action="api_token_revoked",
            entity_type="api_token",
            entity_id=row.id,
            user_id=actor.id,
            before_state=_audit_state(row),
        )
        await db.commit()
        await db.refresh(row)
    return row


@router.get("/users/me/tokens", response_model=list[ApiTokenRead])
async def list_my_tokens(
    user: User = Depends(require("tokens.manage")),
    db: AsyncSession = Depends(get_db),
):
    _refuse_token(user)
    rows = await db.execute(
        select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.created_at.desc())
    )
    return rows.scalars().all()


@router.post("/users/me/tokens", response_model=ApiTokenCreated, status_code=201)
async def create_my_token(
    body: ApiTokenCreate,
    user: User = Depends(require("tokens.manage")),
    db: AsyncSession = Depends(get_db),
):
    _refuse_token(user)
    perms: list[str] | None = None
    if body.permissions is not None:
        wanted = list(dict.fromkeys(body.permissions))
        unknown = sorted(set(wanted) - known_permissions())
        if unknown:
            raise HTTPException(422, detail=f"Unknown permissions: {', '.join(unknown)}")
        # Anything the caller holds somewhere: the token is narrowed again
        # per scope on every request, so it can never exceed its owner.
        held = await permissions_for(user, BoundScope.of(ANYWHERE))
        missing = sorted(set(wanted) - held)
        if missing:
            raise HTTPException(
                422, detail=f"You do not hold these permissions: {', '.join(missing)}"
            )
        perms = sorted(wanted)
    plaintext, prefix, digest = generate_token()
    now = datetime.now(UTC)
    row = ApiToken(
        user_id=user.id,
        name=body.name.strip() or body.name,
        token_prefix=prefix,
        token_hash=digest,
        permissions=perms,
        expires_at=now + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
        created_at=now,
    )
    db.add(row)
    await db.flush()
    await log_action(
        db=db,
        action="api_token_created",
        entity_type="api_token",
        entity_id=row.id,
        user_id=user.id,
        after_state=_audit_state(row),
    )
    await db.commit()
    await db.refresh(row)
    return ApiTokenCreated(**ApiTokenRead.model_validate(row).model_dump(), token=plaintext)


@router.delete("/users/me/tokens/{token_id}", response_model=ApiTokenRead)
async def revoke_my_token(
    token_id: int,
    user: User = Depends(require("tokens.manage")),
    db: AsyncSession = Depends(get_db),
):
    _refuse_token(user)
    row = await db.get(ApiToken, token_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, detail="Token not found")
    return await _revoke(db, row, user)


@router.get("/admin/users/{user_id}/tokens", response_model=list[ApiTokenRead])
async def list_user_tokens(
    user_id: int,
    actor: User = Depends(require("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    _refuse_token(actor)
    if await db.get(User, user_id) is None:
        raise HTTPException(404, detail="User not found")
    rows = await db.execute(
        select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.created_at.desc())
    )
    return rows.scalars().all()


@router.delete("/admin/tokens/{token_id}", response_model=ApiTokenRead)
async def revoke_any_token(
    token_id: int,
    actor: User = Depends(require("users.manage")),
    db: AsyncSession = Depends(get_db),
):
    _refuse_token(actor)
    row = await db.get(ApiToken, token_id)
    if row is None:
        raise HTTPException(404, detail="Token not found")
    return await _revoke(db, row, actor)
