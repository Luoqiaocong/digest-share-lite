"""AI 原始笔记结构化抽取引擎（v0.3）。

双路径容错策略（兼容 DeepSeek 官方及任意 OpenAI 兼容通道）：
1. 主路径（tool_call）：通过 Function Calling + 强制 tool_choice，由工具 JSON Schema 约束输出；
2. 回退路径（prompt_fallback）：当上游通道不支持工具调用或校验失败时，把字段契约与 JSON 骨架
   注入系统提示词，解析文本输出；若 Pydantic 校验失败，将精简报错回灌给模型自纠重试；
3. 防编造护栏：原文未出现且用户未显式指定的 source_url 会被自动剥离，避免模型幻觉编造链接。
"""

from __future__ import annotations

import json
from typing import Any, Protocol

import httpx
from pydantic import HttpUrl, ValidationError

from .config import settings
from .schemas import (
    CardRequest,
    ExtractCardRequest,
    ExtractCardResponse,
    SourceType,
)

_TOOL_NAME = "save_digest_card"
_TOOL_DESCRIPTION = "将用户提供的零散读书、播客或文章笔记整理为结构化知识卡片。"

_TOOL_SYSTEM_PROMPT = (
    "你是一名严谨的知识笔记整理助手。请把用户提供的零散笔记提炼为结构化知识卡片，"
    "并必须通过调用工具 save_digest_card 输出结果。\n"
    "要求：\n"
    "1. title 简明准确（不超过 200 字），summary 用 1-2 句话概括核心洞察。\n"
    "2. key_points 提炼 2-6 条关键观点，quotes 仅摘录原文中确实存在的金句（没有则返回空数组）。\n"
    "3. tags 提炼 2-5 个简短中文或英文标签。\n"
    "4. 严禁编造 source_url：若原文中没有明确的 http/https 链接，必须省略或填 null。"
)

_FALLBACK_SYSTEM_PROMPT = (
    "你是一名严谨的知识笔记整理助手。请把用户提供的零散笔记提炼为一个严格符合下方 Schema 的 JSON 对象。\n"
    "必须遵守：\n"
    "1. 字段名与嵌套层级必须完全一致，禁止增删字段。\n"
    "2. source_type 只能从 \"book\"、\"podcast\"、\"article\"、\"note\" 中选择。\n"
    "3. 严禁编造 source_url：若原文未出现明确 http/https 链接，填 null。\n"
    "4. 只输出纯 JSON 对象本身，不要包含任何解释性文字或 Markdown 代码块。\n\n"
    "期望的 JSON 结构骨架（null/空示例处请按原文实际内容填写）：\n"
    "{\n"
    '  "title": "卡片标题（必填，1-200字）",\n'
    '  "source_type": "book | podcast | article | note",\n'
    '  "source_url": null,\n'
    '  "payload": {\n'
    '    "summary": "一句话核心总结（必填）",\n'
    '    "key_points": ["核心观点1", "核心观点2"],\n'
    '    "quotes": ["原文金句（可选，没有就给空数组）"],\n'
    '    "tags": ["标签1", "标签2"]\n'
    "  }\n"
    "}"
)


class ExtractionError(RuntimeError):
    """结构化抽取在主路径与重试兜底后仍失败时抛出。"""


class LLMClient(Protocol):
    async def complete_with_tool(
        self,
        messages: list[dict[str, str]],
        tool_name: str,
        tool_description: str,
        parameters_schema: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def complete_text(self, messages: list[dict[str, str]]) -> str: ...


class OpenAICompatibleLLMClient:
    """基于 httpx 直调 OpenAI 兼容 /chat/completions 接口（默认适配 DeepSeek 官方）。"""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float = 30.0,
        disable_thinking: bool = False,
    ) -> None:
        self._api_key = api_key
        self._endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._disable_thinking = disable_thinking

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    async def _post_completion(self, request_body: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            response = await client.post(
                self._endpoint,
                headers=self._headers(),
                json=request_body,
            )
            response.raise_for_status()
            return response.json()

    async def complete_with_tool(
        self,
        messages: list[dict[str, str]],
        tool_name: str,
        tool_description: str,
        parameters_schema: dict[str, Any],
    ) -> dict[str, Any]:
        request_body: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.2,
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "description": tool_description,
                        "parameters": parameters_schema,
                    },
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": tool_name}},
        }
        if self._disable_thinking:
            request_body["reasoning_effort"] = "none"

        data = await self._post_completion(request_body)
        choices = data.get("choices") or []
        if not choices:
            raise ValueError("LLM 响应缺少 choices 字段")

        message = choices[0].get("message") or {}
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            raise ValueError("LLM 未按要求返回 tool_calls")

        raw_arguments = (tool_calls[0].get("function") or {}).get("arguments")
        if isinstance(raw_arguments, dict):
            return raw_arguments
        if isinstance(raw_arguments, str):
            return parse_json_object(raw_arguments)
        raise ValueError(f"无法解析 tool_calls arguments: {type(raw_arguments).__name__}")

    async def complete_text(self, messages: list[dict[str, str]]) -> str:
        request_body: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.2,
        }
        data = await self._post_completion(request_body)
        choices = data.get("choices") or []
        if not choices:
            raise ValueError("LLM 响应缺少 choices 字段")
        content = (choices[0].get("message") or {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("LLM 返回了空文本内容")
        return content


def parse_json_object(raw_output: str) -> dict[str, Any]:
    """容错解析模型输出的 JSON 对象：自动剥离 ```json 围栏与前后废话。"""
    cleaned = raw_output.strip()

    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1] if "\n" in cleaned else cleaned
        if cleaned.rstrip().endswith("```"):
            cleaned = cleaned.rstrip()[:-3]
        cleaned = cleaned.strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start_index = cleaned.find("{")
        end_index = cleaned.rfind("}")
        if start_index == -1 or end_index <= start_index:
            raise ValueError(f"模型输出中未找到合法 JSON 对象: {raw_output[:160]!r}")
        parsed = json.loads(cleaned[start_index : end_index + 1])

    if not isinstance(parsed, dict):
        raise ValueError(f"期望 JSON 对象(dict)，实际得到 {type(parsed).__name__}")
    return parsed


def _brief_error(exc: Exception, limit: int = 400) -> str:
    return str(exc).replace("\n", " ")[:limit]


def _normalize_url_for_match(url: str) -> str:
    return url.strip().rstrip("/")


def apply_anti_fabrication_guard(
    extracted: dict[str, Any],
    raw_text: str,
    explicit_source_type: SourceType | None,
    explicit_source_url: HttpUrl | None,
) -> tuple[dict[str, Any], list[str]]:
    """防编造护栏：优先保留用户显式输入，并拦截原文中根本没出现过的幻觉链接。"""
    guarded = dict(extracted)
    warnings: list[str] = []

    if explicit_source_type is not None:
        guarded["source_type"] = explicit_source_type

    if explicit_source_url is not None:
        guarded["source_url"] = str(explicit_source_url)
        return guarded, warnings

    raw_url = guarded.get("source_url")
    if raw_url is None:
        return guarded, warnings

    if not isinstance(raw_url, str) or not raw_url.strip() or raw_url.strip().lower() in {"null", "none", "n/a"}:
        guarded["source_url"] = None
        return guarded, warnings

    normalized_url = _normalize_url_for_match(raw_url)
    if not normalized_url.startswith(("http://", "https://")) or normalized_url not in raw_text:
        guarded["source_url"] = None
        warnings.append("已自动移除模型推测但原文未出现的 source_url")

    return guarded, warnings


def _build_user_prompt(request_data: ExtractCardRequest) -> str:
    hints: list[str] = []
    if request_data.source_type is not None:
        hints.append(f"来源类型已指定为: {request_data.source_type}")
    if request_data.source_url is not None:
        hints.append(f"原文链接已指定为: {request_data.source_url}")
    hint_block = ("\n".join(hints) + "\n\n") if hints else ""
    return f"{hint_block}以下是原始笔记内容：\n{request_data.raw_text}"


class DigestCardExtractor:
    def __init__(self, llm_client: LLMClient, max_retries: int = 2) -> None:
        self._llm_client = llm_client
        self._max_retries = max(1, max_retries)

    async def extract(self, request_data: ExtractCardRequest) -> ExtractCardResponse:
        user_prompt = _build_user_prompt(request_data)

        # 路径 1（主通道）：Function Calling 强制工具调用
        try:
            raw_tool_args = await self._llm_client.complete_with_tool(
                messages=[
                    {"role": "system", "content": _TOOL_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                tool_name=_TOOL_NAME,
                tool_description=_TOOL_DESCRIPTION,
                parameters_schema=CardRequest.model_json_schema(),
            )
            guarded, warnings = apply_anti_fabrication_guard(
                raw_tool_args,
                request_data.raw_text,
                request_data.source_type,
                request_data.source_url,
            )
            card = CardRequest.model_validate(guarded)
            return ExtractCardResponse(
                card=card,
                strategy="tool_call",
                attempts=1,
                warnings=warnings,
            )
        except Exception:
            # 上游不支持 tool_choice / 思考模式冲突 / 返回参数未过校验 -> 平滑回退到路径 2
            pass

        # 路径 2（兜底自纠）：Schema 骨架注入提示词 + Pydantic 报错回灌重试
        messages: list[dict[str, str]] = [
            {"role": "system", "content": _FALLBACK_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]
        last_error: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            raw_output = ""
            try:
                raw_output = await self._llm_client.complete_text(messages)
                parsed = parse_json_object(raw_output)
                guarded, warnings = apply_anti_fabrication_guard(
                    parsed,
                    request_data.raw_text,
                    request_data.source_type,
                    request_data.source_url,
                )
                card = CardRequest.model_validate(guarded)
                return ExtractCardResponse(
                    card=card,
                    strategy="prompt_fallback",
                    attempts=attempt,
                    warnings=warnings,
                )
            except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < self._max_retries:
                    messages.append({"role": "assistant", "content": raw_output or "{}"})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"上次输出未通过 Schema 校验，请仅修复以下问题并重新输出纯 JSON 对象：{_brief_error(exc)}"
                            ),
                        }
                    )
            except Exception as exc:
                last_error = exc
                break

        raise ExtractionError(
            f"AI 结构化抽取失败（已尝试主通道与 {self._max_retries} 次回退重试）：{_brief_error(last_error) if last_error else 'unknown error'}"
        )


def get_card_extractor() -> DigestCardExtractor | None:
    api_key = (settings.LLM_API_KEY or "").strip()
    if not api_key:
        return None
    llm_client = OpenAICompatibleLLMClient(
        api_key=api_key,
        base_url=settings.LLM_BASE_URL,
        model=settings.LLM_MODEL,
        timeout_seconds=settings.LLM_TIMEOUT_SECONDS,
        disable_thinking=settings.LLM_DISABLE_THINKING,
    )
    return DigestCardExtractor(
        llm_client=llm_client,
        max_retries=settings.LLM_MAX_RETRIES,
    )
