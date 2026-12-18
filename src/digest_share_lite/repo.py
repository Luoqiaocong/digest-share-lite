from datetime import datetime

from fastapi import Depends
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .db import get_db
from .models import CardShare, DigestCard
from .schemas import CardRequest


class CardRepo:
    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    async def create(self, card_data: CardRequest) -> DigestCard:
        digest_card = DigestCard(**card_data.model_dump(mode="json"))
        self.db.add(digest_card)
        await self.db.flush()
        return digest_card

    async def get_by_id(self, card_id: int) -> DigestCard | None:
        return await self.db.get(DigestCard, card_id)


class ShareRepo:
    def __init__(self, db: AsyncSession = Depends(get_db)):
        self.db = db

    async def create(
        self,
        card_id: int,
        token: str,
        password_hash: str | None = None,
        expires_at: datetime | None = None,
        max_views: int | None = None,
    ) -> CardShare:
        share = CardShare(
            card_id=card_id,
            token=token,
            password_hash=password_hash,
            expires_at=expires_at,
            max_views=max_views,
        )
        self.db.add(share)
        await self.db.flush()
        return share

    async def get_by_id(self, share_id: int) -> CardShare | None:
        return await self.db.get(CardShare, share_id)
    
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