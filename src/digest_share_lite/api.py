from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import HTMLResponse
from fastapi_utils.cbv import cbv

from .config import settings
from .rate_limit import check_unlock_rate_limit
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
class DigestShareRouter:
    service: DigestShareService = Depends()
    UNLOCK_COOKIE_NAME = "digest_unlock"
    @router.post(
        "/cards",
        status_code=status.HTTP_201_CREATED,
        tags=["Cards"],
        summary="创建结构化知识卡片",
    )
    async def create_card(self,
                          card: CardRequest) -> CardResponse:
        """
        Create a new card
        """
        return await self.service.create_card(card)
    
    @router.post(
        "/cards/{card_id}/shares",
        status_code=status.HTTP_201_CREATED,
        tags=["Shares"],
        summary="为卡片生成分享链接",
    )
    async def create_share(self,
                          card_id: int,
                          req: ShareRequest) -> ShareResponse:
        """
        Create a new share
        """
        return await self.service.create_share(card_id, req)
    
    @router.delete(
        "/shares/{token}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["Shares"],
        summary="撤销分享链接",
    )
    async def delete_share(self,
                          token:str) -> None:
        """
        Delete a share
        """
        await self.service.revoke_share(token)
        
    @router.get(
        "/shares/{token}",
        status_code=status.HTTP_200_OK,
        tags=["Shares"],
        summary="预检分享链接状态",
    )
    async def inspect_share(self,
                          token:str) -> ShareInspectResponse:
        """
        Inspect a share
        """
        return await self.service.inspect_share(token)
        
    @staticmethod
    def _cookie_path(token: str) -> str:
        return f"{API_V1_STR}/s/{token}"

    @router.post(
        "/shares/{token}/unlock",
        status_code=status.HTTP_200_OK,
        tags=["Shares"],
        summary="校验密码并解锁分享卡片",
        dependencies=[Depends(check_unlock_rate_limit)],
        responses={
            403: {"description": "访问密码错误"},
            404: {"description": "分享链接不存在或已撤销"},
            410: {"description": "分享链接已过期或达到最大查看次数"},
            429: {"description": "解锁尝试过于频繁"},
        },
    )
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
        ticket = request.cookies.get(self.UNLOCK_COOKIE_NAME)
        result = await self.service.open_share_page(token, ticket)

        if result.page == "card":
            html = render_card_page(result.card, result.view_count)
        elif result.page == "unlock":
            html = render_unlock_page(token, result.title, result.source_type)
        else:
            html = render_unavailable_page(result.reason)

        res = HTMLResponse(content=html, status_code=result.status_code)
        if result.clear_cookie:
            res.delete_cookie(
                self.UNLOCK_COOKIE_NAME,
                path=self._cookie_path(token),
            )
        return res
    
        