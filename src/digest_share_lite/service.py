from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, HTTPException, status
from pydantic import HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from .transaction import TransactionMixin

from .config import settings
from .db import get_db
from .models import CardShare
from .repo import CardRepo, ShareRepo
from .schemas import (
    CardRequest,
    CardResponse,
    ShareRequest,
    ShareResponse,
    ShareResponseBase,
    ShareInspectResponse,
    SharedCardResponse,
)
from .security import (
    generate_share_token,
    hash_password,
    issue_unlock_ticket,
    verify_password,
    verify_unlock_ticket,
)


@dataclass(slots=True)
class SharePageResult:
    page: Literal["card", "unlock", "unavailable"]
    status_code: int = status.HTTP_200_OK
    reason: str | None = None
    title: str | None = None
    source_type: str | None = None
    card: CardResponse | None = None
    view_count: int = 0
    clear_cookie: bool = False


class DigestShareService(TransactionMixin):
    def __init__(
        self,
        db: AsyncSession = Depends(get_db),
        card_repo: CardRepo = Depends(),
        share_repo: ShareRepo = Depends()
    ):
        self.db = db
        self.card_repo = card_repo
        self.share_repo = share_repo
        
    @staticmethod
    def _is_expired(share: CardShare) -> bool:
        expires_at = share.expires_at
        if expires_at is None:
            return False
        if expires_at.tzinfo is None:  # sqlite专属判断
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= datetime.now(timezone.utc)
    
    @staticmethod
    def _is_view_limit_reached(share: CardShare) -> bool:
        return share.max_views is not None and share.view_count >= share.max_views
    
    async def _get_card_or_404(self, card_id: int):
        card = await self.card_repo.get_by_id(card_id)
        if not card:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
        return card
    
    async def create_card(self, card_data: CardRequest) -> CardResponse:
        async with self.transaction_scope():
            digest_card = await self.card_repo.create(card_data)
        return CardResponse.model_validate(digest_card)

    async def create_share(self, card_id: int, share_data: ShareRequest) -> ShareResponse:
        await self._get_card_or_404(card_id)

        password_hash: str | None = None
        expires_at: datetime | None = None

        if share_data.password is not None:
            password_hash = await hash_password(share_data.password)
        if share_data.expires_in_days is not None:
            expires_at = datetime.now(timezone.utc) + timedelta(days=share_data.expires_in_days)

        token = generate_share_token()
        async with self.transaction_scope():
            share = await self.share_repo.create(
                card_id=card_id,
                token=token,
                password_hash=password_hash,
                expires_at=expires_at,
                max_views=share_data.max_views,
            )
        share_url = f"{settings.SHARE_BASE_URL.rstrip('/')}/api/v1/s/{share.token}"

        return ShareResponse(
            **ShareResponseBase.model_validate(share).model_dump(),
            url=HttpUrl(share_url),
            has_password=bool(share.password_hash),
        )
    
    
    async def inspect_share(self, token: str) -> ShareInspectResponse:
        share = await self.share_repo.get_by_token(token)
        if not share:
            return ShareInspectResponse(available=False,reason="unavailable")
        if self._is_expired(share):
            return ShareInspectResponse(available=False,reason="expired")
        if self._is_view_limit_reached(share):
            return ShareInspectResponse(available=False,reason="exhausted")
        card = await self._get_card_or_404(share.card_id)

        return ShareInspectResponse(available=True,requires_password=bool(share.password_hash),title=card.title, source_type=card.source_type) # type: ignore
    
    async def unlock_share(self, token: str, password: str | None) ->tuple[SharedCardResponse, str | None]:
        
        share = await self.share_repo.get_by_token(token)
        ticket = None
        
        if not share:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="Share not found")
        if self._is_expired(share):
            raise HTTPException(status_code=status.HTTP_410_GONE,detail="Share expired")
        
        # 第 1 次检查（Fast-Fail 前置快筛）：基于本次 SELECT 快照提前劝退已耗尽链接，
        # 避免白跑 ~70ms Argon2 验密与写锁，也防止已作废链接误报 403 密码错误（不能防并发超卖）
        if self._is_view_limit_reached(share):
            raise HTTPException(status_code=status.HTTP_410_GONE,detail="Share exhausted")
        
        if share.password_hash:
            if not password or not await verify_password(password, share.password_hash):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,detail="Invalid password")
            if share.max_views is None:
                ticket = issue_unlock_ticket(token, share.password_hash, settings.SIGNING_SECRET, settings.UNLOCK_TICKET_TTL_SECONDS)
        
            
        card = await self._get_card_or_404(share.card_id)  
        async with self.transaction_scope():
            # 第 2 次检查（并发最终裁决）：靠 SQL 条件原子 UPDATE 防超卖，
            # 若并发请求在验密期间抢光了最后名额，此处返回 None 并拦下
            view_count = await self.share_repo.try_increment_views(share.id)
        if view_count is None:
            raise HTTPException(status_code=status.HTTP_410_GONE,detail="Share exhausted")
        
        
        return (SharedCardResponse(card=CardResponse.model_validate(card), view_count=view_count),ticket)
        
    async def revoke_share(self, token: str):
        share = await self.share_repo.get_by_token(token)
        if not share:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="Share not found")
        async with self.transaction_scope():
            deleted = await self.share_repo.delete(share.id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    
    async def open_share_page(
        self,
        token: str,
        ticket: str | None,
    ) -> SharePageResult:
        share = await self.share_repo.get_by_token(token)
        if not share:
            return SharePageResult(
                page="unavailable",
                status_code=status.HTTP_404_NOT_FOUND,
                reason="unavailable",
                clear_cookie=bool(ticket),
            )
        if self._is_expired(share):
            return SharePageResult(
                page="unavailable",
                status_code=status.HTTP_410_GONE,
                reason="expired",
                clear_cookie=bool(ticket),
            )
        # 前置快筛：已达上限直接渲染 410 失效页（免得加密链接还先弹出密码框误导用户）
        if self._is_view_limit_reached(share):
            return SharePageResult(
                page="unavailable",
                status_code=status.HTTP_410_GONE,
                reason="exhausted",
                clear_cookie=bool(ticket),
            )

        card = await self._get_card_or_404(share.card_id)

        # 加密链接：仅不限次且验票通过时直出卡片，否则退回解锁页并清理死 Cookie
        if share.password_hash:
            if (
                ticket
                and share.max_views is None
                and verify_unlock_ticket(ticket, token, share.password_hash, settings.SIGNING_SECRET)
            ):
                return SharePageResult(
                    page="card",
                    card=CardResponse.model_validate(card),
                    view_count=share.view_count,
                )
            return SharePageResult(
                page="unlock",
                title=card.title,
                source_type=card.source_type,
                clear_cookie=bool(ticket),
            )

        # 免密链接：原子递增查看次数（并发抢输直接转 410 exhausted 页面）
        async with self.transaction_scope():
            view_count = await self.share_repo.try_increment_views(share.id)
        if view_count is None:
            return SharePageResult(
                page="unavailable",
                status_code=status.HTTP_410_GONE,
                reason="exhausted",
                clear_cookie=bool(ticket),
            )
        return SharePageResult(
            page="card",
            card=CardResponse.model_validate(card),
            view_count=view_count,
        )