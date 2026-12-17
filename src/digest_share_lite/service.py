from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status
from pydantic import HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from digest_share_lite.TransactionMixin import TransactionMixin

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
from .security import generate_share_token, hash_password, issue_ticket, verify_password, verify_ticket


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
        expires = share.expires_at
        if expires is None:
            return False
        if expires.tzinfo is None:  # sqlite专属判断
           expires = expires.replace(tzinfo=timezone.utc)
        return expires <= datetime.now(timezone.utc)
    
    async def _get_card(self,card_id:int):
        card  = await self.card_repo.get_by_id(card_id)
        if not card :
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="Card not found")
        return card
    
    async def create_card(self, card: CardRequest) -> CardResponse:
        async with self.transaction_scope():
            digest_card = await self.card_repo.create(card)
        return CardResponse.model_validate(digest_card)
    
    
    async def create_share(self, card_id: int, req: ShareRequest) -> ShareResponse:
        await self._get_card(card_id)
        
        pwd_hash: str | None = None
        expires_at: datetime | None = None
        
        if req.password is not None:
            pwd_hash = await hash_password(req.password)
        if req.expires_in_days is not None:
            expires_at = datetime.now(timezone.utc) + timedelta(days=req.expires_in_days)
            
        token = generate_share_token()
        async with self.transaction_scope():
            share = await self.share_repo.create(card_id, token, pwd_hash, expires_at)
        url =  f"{settings.SHARE_BASE_URL.rstrip('/')}/api/v1/s/{share.token}"
        
        return ShareResponse(**ShareResponseBase.model_validate(share).model_dump(), url=HttpUrl(url),has_password=bool(share.password_hash))
    
    
    async def inspect_share(self, token: str) -> ShareInspectResponse:
        share = await self.share_repo.get_by_token(token)
        if not share:
            return ShareInspectResponse(available=False,reason="unavailable")
        if self._is_expired(share):
            return ShareInspectResponse(available=False,reason="expired")
        card  = await self._get_card(share.card_id)

        return ShareInspectResponse(available=True,requires_password=bool(share.password_hash),title=card.title, source_type=card.source_type) # type: ignore
    
    async def unlock_share(self, token: str, password: str | None) ->tuple[SharedCardResponse, str | None]:
        
        share = await self.share_repo.get_by_token(token)
        ticket = None
        
        if not share:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="Share not found")
        if self._is_expired(share):
            raise HTTPException(status_code=status.HTTP_410_GONE,detail="Share expired")
        
        if share.password_hash:
            if not password or not await verify_password(password, share.password_hash):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,detail="Invalid password")
        
        
            ticket = issue_ticket(token,share.password_hash,settings.SIGNING_SECRET,settings.UNLOCK_TICKET_TTL_SECONDS)
        card  = await self._get_card(share.card_id)  
        async with self.transaction_scope():
            view_count = await self.share_repo.bump_view_count(share.id)
        
        return (SharedCardResponse(card=CardResponse.model_validate(card), view_count=view_count),ticket)
        
    async def revoke_share(self, token: str):
        share = await self.share_repo.get_by_token(token)
        if not share:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,detail="Share not found")
        async with self.transaction_scope():
            deleted = await self.share_repo.delete(share.id)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    
    async def get_card_by_ticket(self,token:str,ticket:str)->SharedCardResponse | None:
        share = await self.share_repo.get_by_token(token)
        if not share or self._is_expired(share) or not share.password_hash:
            return None
        
        if not verify_ticket(ticket,token,share.password_hash,settings.SIGNING_SECRET):
            return None
        
        card  = await self._get_card(share.card_id)
        
        return SharedCardResponse(card=CardResponse.model_validate(card), view_count=share.view_count)