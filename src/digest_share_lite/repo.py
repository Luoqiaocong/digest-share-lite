from datetime import datetime

from fastapi import Depends
from sqlalchemy import select, update,or_
from sqlalchemy.ext.asyncio import AsyncSession

from digest_share_lite.db import get_db
from digest_share_lite.schemas import CardRequest

from .models import CardShare, DigestCard


class CardRepo:
    def __init__(self, db: AsyncSession=Depends(get_db)):
        self.db = db
        
    
    async def create(self, card: CardRequest) -> DigestCard:
        digest_card = DigestCard(**card.model_dump(mode="json"))
        self.db.add(digest_card)
        await self.db.flush()
        return digest_card
        
    async def get_by_id(self, id: int) -> DigestCard | None:
        return await self.db.get(DigestCard, id)
    
    
class ShareRepo:
    def __init__(self, db: AsyncSession=Depends(get_db)):
        self.db = db
        
        
    async def create(
        self,
        card_id: int,
        token: str,
        pwd_hash: str | None = None,
        expires_at: datetime | None = None,
        max_views: int | None = None
    ) -> CardShare:
        share_card = CardShare(
            card_id=card_id,
            token=token,
            password_hash=pwd_hash,
            expires_at=expires_at,
            max_views=max_views
        )
        self.db.add(share_card)
        await self.db.flush()
        return share_card
    
    async def get_by_id(self, id: int) -> CardShare | None:
        return await self.db.get(CardShare, id)
    
    async def get_by_token(self, token: str) -> CardShare | None:
        return (await self.db.execute(select(CardShare).where(CardShare.token == token))).scalar_one_or_none()
    
    async def delete(self, share_id: int) -> bool:
        share = await self.get_by_id(share_id)
        if share is None:
            return False
        await self.db.delete(share)
        await self.db.flush()
        return True
    
    
    async def try_increment_views(self, share_id: int) -> int | None:
        stmt = (
            update(CardShare)
            .where(
                CardShare.id == share_id,
                or_(
                    CardShare.max_views.is_(None),
                    CardShare.view_count < CardShare.max_views,
                ),
            )
            .values(view_count=CardShare.view_count + 1)
            .returning(CardShare.view_count)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()