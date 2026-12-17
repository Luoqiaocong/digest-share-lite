from fastapi import APIRouter, Depends, Request, Response, status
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
from .config import settings
API_V1_STR = "/api/v1"

router = APIRouter(prefix=API_V1_STR)

@cbv(router)
class UserRouter:
    service: DigestShareService = Depends()
    UNLOCK_COOKIE_NAME = "digest_unlock"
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
        
    @staticmethod
    def _cookie_path(token: str) -> str:
        return f"{API_V1_STR}/s/{token}"

    @router.post("/shares/{token}/unlock", status_code=status.HTTP_200_OK)
    async def unlock_share(
        self,
        token: str,
        req: UnlockShareRequest,
        response: Response,
    ) -> SharedCardResponse:
        """
        Unlock a share
        """
        res, ticket = await self.service.unlock_share(token, req.password)
        if ticket:
            response.set_cookie(
                key=self.UNLOCK_COOKIE_NAME,
                value=ticket,
                httponly=True,
                secure=settings.SHARE_BASE_URL.startswith("https://"),
                samesite="lax",
                path=self._cookie_path(token),
                max_age=settings.UNLOCK_TICKET_TTL_SECONDS,
            )
        return res

    @router.get("/s/{token}", status_code=status.HTTP_200_OK, response_class=HTMLResponse)
    async def share_page(self, token: str, request: Request) -> HTMLResponse:
        """
        Share page
        """
        info = await self.service.inspect_share(token)

        # 1. 不可用（不存在 / 已撤销 / 已过期）
        if not info.available:
            code = (
                status.HTTP_410_GONE
                if info.reason == "expired"
                else status.HTTP_404_NOT_FOUND
            )
            res = HTMLResponse(
                content=render_unavailable_page(info.reason),
                status_code=code,
            )
            if request.cookies.get(self.UNLOCK_COOKIE_NAME):
                res.delete_cookie(
                    self.UNLOCK_COOKIE_NAME,
                    path=self._cookie_path(token),
                )
            return res

        # 2. 免密链接：直接解锁渲染
        if not info.requires_password:
            unlocked, _ = await self.service.unlock_share(token, None)
            return HTMLResponse(
                content=render_card_page(unlocked.card, unlocked.view_count)
            )

        # 3. 加密链接：有合法票据直接渲染，否则退回解锁页并清理死 Cookie
        ticket = request.cookies.get(self.UNLOCK_COOKIE_NAME)
        unlocked = await self.service.get_card_by_ticket(token, ticket) if ticket else None
        if unlocked:
            return HTMLResponse(
                content=render_card_page(unlocked.card, unlocked.view_count)
            )

        res = HTMLResponse(
            content=render_unlock_page(token, info.title, info.source_type)
        )
        if ticket:
            res.delete_cookie(
                self.UNLOCK_COOKIE_NAME,
                path=self._cookie_path(token),
            )
        return res
    
        