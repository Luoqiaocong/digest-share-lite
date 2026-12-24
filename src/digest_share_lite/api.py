from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from fastapi_utils.cbv import cbv

from .config import settings
from .extractor import DigestCardExtractor, ExtractionError, get_card_extractor
from .rate_limit import check_unlock_rate_limit
from .renderer import (
    render_card_page,
    render_unavailable_page,
    render_unlock_page,
)
from .schemas import (
    CardRequest,
    CardResponse,
    ExtractCardRequest,
    ExtractCardResponse,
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
    async def create_card(self, body: CardRequest) -> CardResponse:
        """
        Create a new card
        """
        return await self.service.create_card(body)

    @router.post(
        "/cards/extract",
        status_code=status.HTTP_200_OK,
        tags=["Cards"],
        summary="AI 自动提炼原始笔记为结构化卡片",
        responses={
            502: {"description": "上游 LLM 结构化抽取失败"},
            503: {"description": "未配置 LLM_API_KEY"},
        },
    )
    async def extract_card(
        self,
        body: ExtractCardRequest,
        extractor: DigestCardExtractor | None = Depends(get_card_extractor),
    ) -> ExtractCardResponse:
        """
        Extract structured card draft from raw notes using LLM (tool_call -> prompt fallback)
        """
        if extractor is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="LLM_API_KEY 未配置，请在 .env 中填入 DeepSeek API Key 后重试",
            )
        try:
            return await extractor.extract(body)
        except ExtractionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=str(exc),
            ) from exc

    @router.post(
        "/cards/{card_id}/shares",
        status_code=status.HTTP_201_CREATED,
        tags=["Shares"],
        summary="为卡片生成分享链接",
    )
    async def create_share(self, card_id: int, body: ShareRequest) -> ShareResponse:
        """
        Create a new share
        """
        return await self.service.create_share(card_id, body)
    
    @router.delete(
        "/shares/{token}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["Shares"],
        summary="撤销分享链接",
    )
    async def revoke_share(self, token: str) -> None:
        """
        Revoke a share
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
    def _build_cookie_path(token: str) -> str:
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
        body: UnlockShareRequest,
        response: Response,
    ) -> SharedCardResponse:
        """
        Unlock a share
        """
        unlocked_card, ticket = await self.service.unlock_share(token, body.password)
        if ticket:
            response.set_cookie(
                key=self.UNLOCK_COOKIE_NAME,
                value=ticket,
                httponly=True,
                secure=settings.SHARE_BASE_URL.startswith("https://"),
                samesite="lax",
                path=self._build_cookie_path(token),
                max_age=settings.UNLOCK_TICKET_TTL_SECONDS,
            )
        return unlocked_card

    @router.get(
        "/s/{token}",
        status_code=status.HTTP_200_OK,
        response_class=HTMLResponse,
        tags=["Pages"],
        summary="访客分享页（HTML）",
    )
    async def open_share_page(self, token: str, request: Request) -> HTMLResponse:
        """
        Share page
        """
        ticket = request.cookies.get(self.UNLOCK_COOKIE_NAME)
        page_result = await self.service.open_share_page(token, ticket)

        if page_result.page == "card":
            html_content = render_card_page(page_result.card, page_result.view_count)
        elif page_result.page == "unlock":
            html_content = render_unlock_page(token, page_result.title, page_result.source_type)
        else:
            html_content = render_unavailable_page(page_result.reason)

        html_response = HTMLResponse(content=html_content, status_code=page_result.status_code)
        if page_result.clear_cookie:
            html_response.delete_cookie(
                self.UNLOCK_COOKIE_NAME,
                path=self._build_cookie_path(token),
            )
        return html_response
    
        