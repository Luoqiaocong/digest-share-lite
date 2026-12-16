from fastapi import APIRouter, Depends, status
from fastapi.responses import HTMLResponse
from fastapi_utils.cbv import cbv

from .renderer import (
    render_card_page,
    render_unavailable_page,
    render_unlock_page,
)
from .schemas import (
    CardRequest,
    CardResponse,
    SharedCardResponse,
    ShareRequest,
    ShareResponse,
    ShareInspectResponse,
    UnlockShareRequest,
)
from .service import DigestShareService

API_V1_STR = "/api/v1"

router = APIRouter(prefix=API_V1_STR)

@cbv(router)
class UserRouter:
    service: DigestShareService = Depends()
    @router.post("/cards",status_code=status.HTTP_201_CREATED)
    async def create_card(self,
                          card: CardRequest) -> CardResponse:
        """
        Create a new card
        """
        return await self.service.create_card(card)
    
    @router.post("/cards/{card_id}/shares",status_code=status.HTTP_201_CREATED)
    async def create_share(self,
                          card_id: int,
                          req: ShareRequest) -> ShareResponse:
        """
        Create a new share
        """
        return await self.service.create_share(card_id, req)
    
    @router.delete("/shares/{token}",status_code=status.HTTP_204_NO_CONTENT)
    async def delete_share(self,
                          token:str) -> None:
        """
        Delete a share
        """
        await self.service.revoke_share(token)
        
    @router.get("/shares/{token}",status_code=status.HTTP_200_OK)
    async def inspect_share(self,
                          token:str) -> ShareInspectResponse:
        """
        Inspect a share
        """
        return await self.service.inspect_share(token)
        
    @router.post("/shares/{token}/unlock",status_code=status.HTTP_200_OK)
    async def unlock_share(self,
                          token:str,
                          req: UnlockShareRequest) -> SharedCardResponse:
        """
        Unlock a share
        """
        return await self.service.unlock_share(token, req.password)
    
    @router.get("/s/{token}", status_code=status.HTTP_200_OK, response_class=HTMLResponse)
    async def share_page(self, token: str) -> HTMLResponse:
        """
        Share page
        """
        info = await self.service.inspect_share(token)
        if not info.available:
            code = (
                status.HTTP_410_GONE
                if info.reason == "expired"
                else status.HTTP_404_NOT_FOUND
            )
            return HTMLResponse(
                content=render_unavailable_page(info.reason),
                status_code=code,
            )
        if info.requires_password:
            return HTMLResponse(
                content=render_unlock_page(token, info.title, info.source_type)
            )
        unlocked = await self.service.unlock_share(token, None)
        return HTMLResponse(
            content=render_card_page(unlocked.card, unlocked.view_count)
        )
    
        